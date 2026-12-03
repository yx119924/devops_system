# -*- coding: utf-8 -*-
"""版本记录（发布台账）ViewSet。

端点清单（★ 每个 @action 都要在 `register_release_version.py` 里逐条登记 MenuButton）：

==============================================================  ==================================
``GET/POST/PUT/DELETE /api/release/version/``                   版本 CRUD
``GET    /api/release/version/manifest/?version_no=v2.3.0.0``   按版本号取**全量记录**
``GET    /api/release/version/service_options/``                服务名下拉候选
``POST   /api/release/version/{id}/copy_items/``                从其他版本复制明细
``GET/POST/PUT/DELETE /api/release/version_item/``              明细 CRUD
==============================================================  ==================================

★ 这个模块**不连任何外部系统**：不调 Harbor、不拉 Git、不校验 digest、不触发部署。
  它只是一张台账。所有"自动"都发生在浏览器里（从上一版复制），不在服务端。

★ 为什么 `disable_dept_scope = True`
  DVAdmin 的 `DataLevelPermissionMargeFilter` 对「没有 dept_id 的用户」会 `none()`，
  把用户自己建的数据也掏空（表现为"页面空白，库里数据完好"）。
  台账是全团队共享的，本就不该按部门切分。同款先例：`release/views/pipeline.py`。
"""
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.utils import timezone
from rest_framework import serializers
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated

from dvadmin.release.models import (
    VERSION_STATUS_CHOICES, ReleaseVersion, ReleaseVersionItem,
)
from dvadmin.release import version_logic as vlogic
from dvadmin.utils.json_response import DetailResponse, SuccessResponse
from dvadmin.utils.serializers import CustomModelSerializer
from dvadmin.utils.viewset import CustomModelViewSet


# ===========================================================================
# 序列化器
# ===========================================================================
class LocalDateTimeField(serializers.DateTimeField):
    """把「带时区的入参」统一转成 `settings.TIME_ZONE` 的本地时间再存。

    ★ 为什么需要它（2026-12-03 实测踩到）
      前端 Element 的日期选择器默认 v-model 是 **Date 对象**，提交时经
      `JSON.stringify` 变成 `2026-11-26T10:00:00.000Z`（UTC）。
      而本项目 `USE_TZ = False`，DRF 的 `DateTimeField` 在
      `default_timezone() is None` 时会走：
          `timezone.make_naive(value, datetime.timezone.utc)`
      也就是**直接按 UTC 取 naive**，不做本地时区换算 ⇒
      用户选 18:00，库里存成 10:00，列表显示 10:00。

      这里显式用 `settings.TIME_ZONE`（Asia/Shanghai）做换算：
      UTC 10:00 → 本地 18:00 的 naive datetime。

    ★ 前端已经发本地字符串（`2026-11-26 18:00:00`）时不走这段，
      原样返回 —— 所以前端加 `valueFormat` 和后端这层兜底可以共存。
    """

    def to_internal_value(self, value):
        dt = super().to_internal_value(value)
        if dt is not None and timezone.is_aware(dt):
            dt = timezone.make_naive(dt, timezone.get_current_timezone())
        return dt


class ReleaseVersionSerializer(CustomModelSerializer):
    """版本主表。`item_total` / `item_changed` 来自 `get_queryset` 的 annotate。

    ★ 唯一性校验**不能用 `UniqueValidator`**：它是单字段校验，会把
      "同版本号、不同环境"误判成重复。唯一性在这里手工按
      `(version_no, environment)` 组合判断。
    """

    version_no = serializers.CharField(max_length=64)
    # ★ 用自定义字段兜时区：前端若发 UTC（Date 对象被 JSON 序列化的结果），
    #   DRF 在 USE_TZ=False 下会直接按 UTC 取 naive，少 8 小时。
    release_date = LocalDateTimeField()
    item_total = serializers.SerializerMethodField()
    item_changed = serializers.SerializerMethodField()

    class Meta:
        model = ReleaseVersion
        fields = '__all__'
        read_only_fields = ['id']

    def get_item_total(self, obj):
        # ★ 列表页走 annotate（一次查询）；单条详情没有注解时退回 count()
        if hasattr(obj, 'item_total'):
            return obj.item_total
        return obj.items.count()

    def get_item_changed(self, obj):
        if hasattr(obj, 'item_changed'):
            return obj.item_changed
        return obj.items.filter(is_changed=True).count()

    def to_internal_value(self, data):
        """★ 归一化必须在 `super()` **之前**做。

        查重是按 `(version_no, environment)` 组合做的，两边都必须先清洗：
        版本号带首尾空格、环境写成「 校内」，都会让查重查不到，
        然后在 INSERT 时撞联合唯一索引。

        ★ 同时这也解释了为什么不能只 trim version_no —— 环境的空格
          会让"校内"和"校内 "变成两个不同的 key，联合唯一形同虚设。
        """
        if isinstance(data, dict):
            data = data.copy()
            if 'version_no' in data:
                data['version_no'] = vlogic.normalize_version_no(data.get('version_no'))
            for f in ('environment', 'lab', 'operator'):
                if f in data:
                    data[f] = vlogic.clean_text(data.get(f), 64)
        return super().to_internal_value(data)

    def validate_version_no(self, value):
        normalized = vlogic.normalize_version_no(value)
        if not normalized:
            raise ValidationError('版本号不能为空')
        return normalized

    def validate(self, attrs):
        """(version_no, environment, lab) 三元组唯一。

        ★ 三个字段都可能为空（老数据、或是暂时没填实验室），
          空值同样参与比较 —— 所以"同版本号 + 空环境 + 空实验室"仍只能有一条。
        """
        def _pick(field):
            if field in attrs:
                return attrs.get(field) or ''
            return getattr(self.instance, field, '') or ''

        version_no = _pick('version_no')
        if version_no:
            environment, lab = _pick('environment'), _pick('lab')
            qs = ReleaseVersion.objects.filter(
                version_no=version_no, environment=environment, lab=lab)
            if self.instance is not None:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise ValidationError({
                    'version_no': '「%s / %s」下已存在版本号「%s」'
                                  % (environment or '未填环境', lab or '未填实验室', version_no)})
        return attrs


class ReleaseVersionItemSerializer(CustomModelSerializer):
    """版本明细。唯一性在 `validate` 里手工判 —— 要给出中文提示与"重复了哪个"。"""

    service_name = serializers.CharField(max_length=64)

    class Meta:
        model = ReleaseVersionItem
        fields = '__all__'
        read_only_fields = ['id']

    def validate_service_name(self, value):
        name = vlogic.clean_text(value, vlogic.SERVICE_NAME_MAX)
        if not name:
            raise ValidationError('服务名不能为空')
        return name

    def validate_image(self, value):
        image = vlogic.clean_text(value, vlogic.IMAGE_MAX)
        if not image:
            raise ValidationError('镜像地址不能为空')
        return image

    def validate(self, attrs):
        version = attrs.get('version') or getattr(self.instance, 'version', None)
        name = attrs.get('service_name') or getattr(self.instance, 'service_name', '')
        if version and name:
            qs = ReleaseVersionItem.objects.filter(version=version, service_name=name)
            if self.instance is not None:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise ValidationError(
                    {'service_name': '该版本下已存在服务「%s」，同一版本内服务名不能重复' % name})
        return attrs


# ===========================================================================
# 主表
# ===========================================================================
class ReleaseVersionViewSet(CustomModelViewSet):
    """版本记录"""

    queryset = ReleaseVersion.objects.all()
    serializer_class = ReleaseVersionSerializer
    search_fields = ['version_no', 'operator', 'environment', 'lab', 'note']
    filter_fields = ['status', 'operator', 'environment', 'lab']
    http_method_names = ['get', 'post', 'put', 'delete', 'head', 'options']
    disable_dept_scope = True

    def get_queryset(self):
        qs = ReleaseVersion.objects.annotate(
            item_total=Count('items', distinct=True),
            item_changed=Count('items', filter=Q(items__is_changed=True), distinct=True),
        )
        return qs.order_by('-release_date', '-id')

    def perform_create(self, serializer):
        """★ 兜底撞唯一索引。

        `UniqueValidator` 已挡掉绝大多数重复，但它与 INSERT 之间有窗口：
        并发点两次「保存」仍可能两边都通过校验。异常必须在 atomic 块**外**
        捕获 —— 在里面 catch 之后事务已被标记为 broken，后续查询会报
        "current transaction is aborted"。
        """
        try:
            with transaction.atomic():
                serializer.save(creator=self.request.user)
        except IntegrityError:
            raise ValidationError({'version_no': '该环境与实验室下已存在同名版本号，请勿重复登记'})

    def destroy(self, request, *args, **kwargs):
        """★ 覆写原因：DVAdmin 的 `destroy` 不走 `perform_destroy`（直接 instance.delete()）。
        明细靠 FK CASCADE 一起删，这里没有额外守卫，但保留覆写是为了让返回体一致。"""
        instance = self.get_object()
        instance.delete()
        return DetailResponse(data=[], msg='删除成功')

    # ---- 按版本号取全量记录（给部署脚本/外部系统） -------------------------
    @action(methods=['GET'], detail=False, permission_classes=[IsAuthenticated],
            url_path='manifest')
    def manifest(self, request, *args, **kwargs):
        """`GET /api/release/version/manifest/?version_no=v2.3.0.0`

        ★ 为什么用 query 参数而不是路径参数：DRF 的 `lookup_value_regex` 默认是
          `[^/.]+`（**不匹配点号**），版本号 `v2.3.0.0` 走 `/version/v2.3.0.0/manifest/`
          会 404。改 regex 能绕，但会让同一个 ViewSet 的 detail 路由口径分裂；
          用 query 参数最省事且不破坏其他 CRUD。

        ★ 权限刻意用 `IsAuthenticated` 而不是 `CustomPermission`：
          这是给脚本调用的只读接口，要求它先具备某个"按钮权限"会让自动化很别扭。
          台账本身不含密钥，登录即可读。
        """
        raw = (request.query_params.get('version_no') or '').strip()
        version_no = vlogic.normalize_version_no(raw)
        if not version_no:
            return DetailResponse(data={'version_no': '', 'total': 0, 'changed': 0,
                                        'unchanged': 0, 'items': []},
                                  msg='未提供 version_no')
        obj = ReleaseVersion.objects.filter(version_no=version_no).first()
        if obj is None:
            return DetailResponse(
                data={'version_no': version_no, 'total': 0, 'changed': 0,
                      'unchanged': 0, 'items': [], 'found': False},
                msg='未找到该版本号')
        items = list(obj.items.values(
            'id', 'service_name', 'image', 'sql_version', 'config_version', 'is_changed', 'sort'))
        payload = vlogic.build_manifest_payload({
            'version_no': obj.version_no,
            'release_date': obj.release_date,
            'operator': obj.operator,
            'status': obj.status,
            'note': obj.note,
        }, items)
        payload['found'] = True
        return DetailResponse(data=payload, msg='获取成功')

    # ---- 服务名下拉候选（B 方案：历史 distinct，零维护） --------------------
    @action(methods=['GET'], detail=False, permission_classes=[IsAuthenticated],
            url_path='service_options')
    def service_options(self, request, *args, **kwargs):
        names = (ReleaseVersionItem.objects
                 .exclude(service_name='')
                 .values_list('service_name', flat=True)
                 .distinct()
                 .order_by('service_name')[:200])
        return SuccessResponse(data=[{'label': n, 'value': n} for n in names])

    # ---- 环境 / 实验室的下拉候选（同样从历史值取，零维护） ------------------
    @action(methods=['GET'], detail=False, permission_classes=[IsAuthenticated],
            url_path='label_options')
    def label_options(self, request, *args, **kwargs):
        """`GET /api/release/version/label_options/`

        返回 ``{environments: [{label,value}], labs: [...]}``。

        ★ 为什么不用字典表：这两组取值是现场长出来的（校内/校外、A 客户/B 客户，
          以后还会加），做成字典表就等于"每加一个客户先去维护一次基础数据"。
          取历史 distinct 零维护，新值随时能手打进来（前端 allowCreate）。

        ★ 去重放在 Python 侧而不是 `.distinct().order_by()`：
          MySQL 的 NULL 排序 + DISTINCT 组合有坑（NULL 会被当成一组），
          而这些表的数据量是几十条量级，Python 处理更可控。
        """
        envs = {(x or '').strip() for x in ReleaseVersion.objects.values_list('environment', flat=True)}
        labs = {(x or '').strip() for x in ReleaseVersion.objects.values_list('lab', flat=True)}
        envs.discard('')
        labs.discard('')
        return SuccessResponse(data={
            'environments': [{'label': x, 'value': x} for x in sorted(envs)[:200]],
            'labs': [{'label': x, 'value': x} for x in sorted(labs)[:200]],
        })

    # ---- 从其他版本复制明细 ------------------------------------------------
    @action(methods=['POST'], detail=True, url_path='copy_items')
    def copy_items(self, request, *args, **kwargs):
        """`POST /api/release/version/{id}/copy_items/  {"from_version_id": 3}`

        把源版本的全部明细复制到当前版本，**一律 `is_changed=False`**。
        已存在的服务名跳过（不覆盖用户刚改过的行）。

        返回 `{created, skipped, source}` —— 前端据此提示
        "复制 8 条，跳过 2 条（已存在）"。
        """
        target = self.get_object()
        raw_id = (request.data or {}).get('from_version_id')
        try:
            from_id = int(raw_id)
        except (TypeError, ValueError):
            raise ValidationError({'from_version_id': '请提供源版本 id'})
        if from_id == target.id:
            raise ValidationError({'from_version_id': '源版本不能是自己'})

        source = ReleaseVersion.objects.filter(pk=from_id).first()
        if source is None:
            raise ValidationError({'from_version_id': '源版本不存在'})

        existing = set(target.items.values_list('service_name', flat=True))
        src_rows = list(source.items.values('service_name', 'image', 'sql_version', 'config_version'))
        rows = vlogic.build_copy_rows(src_rows)

        to_create, skipped = [], 0
        base_sort = target.items.count()
        for row in rows:
            if not row['service_name'] or row['service_name'] in existing:
                skipped += 1
                continue
            # ★ 序号按「已确认要建的行数」递增，不用 enumerate 的下标 ——
            #   中间若有跳过，enumerate 会留下空号，看起来像丢了一行
            to_create.append(ReleaseVersionItem(
                version=target,
                service_name=row['service_name'],
                image=row['image'],
                sql_version=row['sql_version'],
                config_version=row['config_version'],
                is_changed=False,
                sort=base_sort + len(to_create) + 1,
                creator=request.user,
            ))
        if to_create:
            ReleaseVersionItem.objects.bulk_create(to_create)
        return SuccessResponse(
            data={'created': len(to_create), 'skipped': skipped, 'source': source.version_no},
            msg='已从 %s 复制 %d 条，跳过 %d 条' % (source.version_no, len(to_create), skipped))


# ===========================================================================
# 明细
# ===========================================================================
class ReleaseVersionItemViewSet(CustomModelViewSet):
    """版本明细。按 `?version_id=` 过滤，不分页（一个版本的服务数是几十的量级）。"""

    queryset = ReleaseVersionItem.objects.all()
    serializer_class = ReleaseVersionItemSerializer
    search_fields = ['service_name', 'image', 'sql_version']
    filter_fields = ['version', 'is_changed']
    http_method_names = ['get', 'post', 'put', 'delete', 'head', 'options']
    disable_dept_scope = True
    pagination_class = None             # ★ 明细必须一次全给：前端要展示全量表

    def get_queryset(self):
        qs = ReleaseVersionItem.objects.all()
        version_id = self.request.query_params.get('version_id')
        if version_id:
            try:
                qs = qs.filter(version_id=int(version_id))
            except (TypeError, ValueError):
                qs = qs.none()
        return qs.order_by('sort', 'id')

    def perform_create(self, serializer):
        version = serializer.validated_data.get('version')
        sort = serializer.validated_data.get('sort')
        # 新增行默认排在末尾（调用方显式给了 sort 就尊重它）
        if sort is None:
            sort = (version.items.count() + 1) if version is not None else 1
        try:
            with transaction.atomic():
                serializer.save(creator=self.request.user, sort=sort)
        except IntegrityError:
            raise ValidationError(
                {'service_name': '该版本下已存在同名服务，不能重复添加'})

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        instance.delete()
        return DetailResponse(data=[], msg='删除成功')
