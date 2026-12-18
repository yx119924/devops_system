"""仅处理选定的服务器与对象。预览不写库，提交在事务内重新计算并核验。"""
import hashlib
import json

from django.core import signing
from django.db import transaction
from django.db.models import Q
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError

from dvadmin.cmdb.models import ServerGrant
from dvadmin.system.models import OperationLog, Role, Users
from dvadmin.utils.json_response import DetailResponse
from dvadmin.utils.perm_helper import has_button
from .server_grant import AssetAdminPermission

MAX_SERVERS = 5000
SALT = 'cmdb.batch-grant.v1'


class Target(serializers.Serializer):
    kind = serializers.ChoiceField(choices=['role', 'user'])
    id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    level = serializers.ChoiceField(choices=['read', 'write'], required=False)


class Batch(serializers.Serializer):
    phase = serializers.ChoiceField(choices=['preview', 'apply'])
    mode = serializers.ChoiceField(choices=['append', 'revoke'])
    servers = serializers.ListField(child=serializers.IntegerField(min_value=1, max_value=2**63 - 1),
                                    allow_empty=False, max_length=MAX_SERVERS)
    all_filtered = serializers.BooleanField(default=False)
    targets = Target(many=True, allow_empty=False, max_length=100)
    proof = serializers.CharField(required=False, max_length=512)

    def validate(self, data):
        ids, targets = data['servers'], data['targets']
        if len(ids) != len(set(ids)) or len(ids) * len(targets) > 20000:
            raise ValidationError('请勿重复选择服务器，且每批授权关系不得超过 20000 条')
        if len({(t['kind'], t['id']) for t in targets}) != len(targets):
            raise ValidationError('授权对象不能重复')
        if data['mode'] == 'append' and any('level' not in t for t in targets):
            raise ValidationError('追加授权必须指定级别')
        if data['phase'] == 'apply' and not data.get('proof'):
            raise ValidationError('请先预览')
        return data


def handle_batch(request, view):
    if not AssetAdminPermission().has_permission(request, view) or not (
        request.user.is_superuser or has_button(request.user, 'serverGrant:Update')
    ):
        raise PermissionDenied('无批量资产授权权限')
    scope = view.filter_queryset(view.get_queryset()).order_by('pk')
    if request.method == 'GET':
        ids = list(scope.values_list('pk', flat=True)[:MAX_SERVERS + 1])
        if len(ids) > MAX_SERVERS:
            raise ValidationError('每次最多选择 5000 台，请缩小筛选范围')
        return DetailResponse(data={'ids': ids})
    form = Batch(data=request.data)
    form.is_valid(raise_exception=True)
    return _execute(request, scope, form.validated_data)


@transaction.atomic
def _execute(request, scope, data):
    apply = data['phase'] == 'apply'
    ids = sorted(data['servers'])
    if not data['all_filtered']:
        scope = scope.filter(pk__in=ids)
    if apply:
        scope = scope.select_for_update()
    servers = list(scope.values('id', 'hostname', 'ip', 'idc_id', 'environment_id', 'business_line_id', 'status')[:len(ids) + 1])
    if [s['id'] for s in servers] != ids:
        raise ValidationError('服务器范围已变化，请刷新后重新选择')

    targets = data['targets']
    names, lookup = {}, Q()
    for kind, model, name in [('role', Role, 'name'), ('user', Users, 'username')]:
        keys = [t['id'] for t in targets if t['kind'] == kind]
        if not keys:
            continue
        qs = model.objects.filter(pk__in=keys).order_by('pk')
        if data['mode'] == 'append':
            qs = qs.filter(**({'status': 1} if kind == 'role' else {'is_active': True}))
        if apply:
            qs = qs.select_for_update()
        names[kind] = dict(qs.values_list('pk', name))
        if len(names[kind]) != len(keys):
            raise ValidationError('授权对象不存在或已停用，请重新选择')
        lookup |= Q(**{kind + '_id__in': keys})

    existing = ServerGrant.objects.filter(lookup, server_id__in=ids).order_by('pk')
    if apply:
        existing = existing.select_for_update()
    current = {}
    for grant in existing.only('server_id', 'role_id', 'user_id', 'level'):
        key = (grant.server_id, grant.role_id, grant.user_id)
        if key in current or bool(grant.role_id) == bool(grant.user_id) or grant.level not in ('read', 'write'):
            raise ValidationError('存在重复或异常授权，请先核对服务器 %s' % grant.server_id)
        current[key] = grant

    counts = dict(added=0, upgraded=0, removed=0, skipped=0)
    insert, upgrade, remove, changes = [], [], [], []
    for sid in ids:
        for t in targets:
            role, user = (t['id'], None) if t['kind'] == 'role' else (None, t['id'])
            old = current.get((sid, role, user))
            before = old.level if old else ''
            after = '' if data['mode'] == 'revoke' else t['level']
            if before == after or (before == 'write' and after == 'read'):
                counts['skipped'] += 1
                continue
            changes.append([sid, t['kind'], t['id'], before, after])
            if not after:
                remove.append(old.pk)
            elif not old:
                insert.append(ServerGrant(server_id=sid, role_id=role, user_id=user, level=after,
                                          creator_id=request.user.pk))
            else:
                upgrade.append(old.pk)
    counts.update(added=len(insert), upgraded=len(upgrade), removed=len(remove))
    snapshot = [request.user.pk, data['mode'], data['all_filtered'], servers, targets, names, changes]
    digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
    if not apply:
        return DetailResponse(data={**counts, 'servers': servers, 'proof': signing.dumps(digest, salt=SALT)})
    try:
        verified = signing.loads(data['proof'], salt=SALT, max_age=300)
    except signing.BadSignature:
        raise ValidationError('预览已失效，请重新预览')
    if verified != digest:
        raise ValidationError('资产或授权发生变化，请重新预览')
    if insert:
        ServerGrant.objects.bulk_create(insert, batch_size=500)
    if upgrade:
        ServerGrant.objects.filter(pk__in=upgrade).update(level='write')
    if remove:
        ServerGrant.objects.filter(pk__in=remove).delete()
    OperationLog.objects.create(
        creator_id=request.user.pk, request_modular='批量资产授权', request_path=request.path,
        request_method='POST', request_msg='批量追加授权' if data['mode'] == 'append' else '批量取消授权',
        request_body=json.dumps({'mode': data['mode'], 'servers': ids, 'targets': targets}),
        json_result=json.dumps({**counts, 'columns': ['server', 'kind', 'id', 'before', 'after'],
                                'changes': changes}, separators=(',', ':')), status=True, response_code='2000')
    return DetailResponse(data=counts, msg='已完成批量授权操作')
