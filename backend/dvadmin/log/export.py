"""私有日志导出。Redis 只缓存任务信息，文件保存在 Django 和 worker 的共享目录。"""
import asyncio
import re
import time
import uuid
from pathlib import Path

import requests
from django.conf import settings
from django.core.cache import cache
from django.http import FileResponse, StreamingHttpResponse
from django.utils.http import content_disposition_header
from rest_framework.exceptions import PermissionDenied

from dvadmin.log.views.source import _search_spec, _safe_index
from dvadmin.utils.json_response import DetailResponse, ErrorResponse
from dvadmin.utils.perm_helper import user_button_codes

DIRECTORY = Path(settings.BASE_DIR) / '.log-exports'
RETENTION = 86400
LEASE = 300


class ExportError(Exception):
    """可以直接展示给用户的导出错误。"""


def checked(data):
    if data.get('timed_out') or data.get('_shards', {}).get('failed') or data.get('terminated_early'):
        raise ExportError('ES 超时或部分分片失败，请稍后重试')
    return data


def key(task_id):
    return 'log-export:' + task_id


def save(job):
    job['updated'] = time.time()
    cache.set(key(job['id']), job, RETENTION)


def public(job):
    return {k: job[k] for k in ('id', 'state', 'done', 'total', 'filename', 'error', 'size', 'updated')}


def owned(task_id, user_id, source_id):
    if not isinstance(task_id, str) or not re.fullmatch('[0-9a-f]{32}', task_id):
        return None
    job = cache.get(key(task_id))
    if not job or job['owner'] != user_id or job['source'] != source_id:
        return None
    if job['state'] == 'ready' and time.time() - job['updated'] >= RETENTION:
        return None
    if job['state'] in ('queued', 'running') and time.time() - job['updated'] > LEASE:
        job.update(state='failed', error='导出任务已超时，请检查后台服务后重试')
    return job


def attachment(job, request):
    path = DIRECTORY / job['id']
    if job['state'] != 'ready' or not path.is_file() or path.stat().st_size != job['size']:
        return ErrorResponse(msg='文件未就绪、已过期或不完整，请重新导出')
    # Django 4.2 的同步 FileResponse 由 ASGI 适配时会整份读入内存。
    async def chunks():
        with path.open('rb') as stream:
            while block := await asyncio.to_thread(stream.read, 256 * 1024):
                yield block

    if hasattr(request, 'scope'):
        response = StreamingHttpResponse(chunks())
    else:
        response = FileResponse(path.open('rb'))
    response['Content-Type'] = 'application/octet-stream'
    response['Content-Length'] = str(job['size'])
    response['Content-Disposition'] = content_disposition_header(True, job['filename'])
    response['Cache-Control'] = 'private, no-store'
    response['X-Accel-Buffering'] = 'no'
    return response


def handle_export(request, source):
    from dvadmin.log.tasks import run_export

    user = request.user
    if not user.is_superuser and not {'logSearch:Search', 'logSearch:Export'} <= user_button_codes(user):
        raise PermissionDenied('需要日志检索和下载权限')
    if source.status != 1:
        return ErrorResponse(msg='数据源已停用')
    body = request.data
    action = body.get('action') if isinstance(body, dict) else None
    recent = f'log-recent:{user.pk}:{source.pk}'
    if action == 'recent':
        jobs = [owned(i, user.pk, source.pk) for i in cache.get(recent, [])]
        return DetailResponse(data=[public(j) for j in jobs if j])
    if action == 'download':
        job = owned(body.get('id'), user.pk, source.pk)
        if not job:
            return ErrorResponse(msg='任务不存在或已过期')
        return attachment(job, request)
    if action not in ('preview', 'start'):
        return ErrorResponse(msg='未知下载操作')
    fmt, order = body.get('format'), body.get('order')
    if fmt not in ('log', 'zip') or order not in ('asc', 'desc') or body.get('scope') not in ('matched', 'context'):
        return ErrorResponse(msg='下载选项无效')
    if body['scope'] == 'context':
        body = dict(body, keyword='', level='')
    try:
        base, index, query, _ = _search_spec(source, body)
        if not _safe_index(index) or index in ('.', '..'):
            raise ValueError('索引无效')
    except (ValueError, TypeError, AttributeError):
        return ErrorResponse(msg='索引或筛选条件无效')
    if action == 'preview':
        try:
            result = requests.post(f'{base}/{index}/_count', json={'query': query},
                                   auth=source.get_auth(), timeout=20)
            result.raise_for_status()
            return DetailResponse(data={'total': checked(result.json())['count']})
        except (requests.RequestException, ExportError, ValueError, KeyError):
            return ErrorResponse(msg='无法统计下载数量，请检查筛选条件或稍后重试')

    task_id = uuid.uuid4().hex
    services = body.get('services')
    label = services[0] if isinstance(services, list) and len(services) == 1 else index
    label = re.sub(r'[^\w.-]+', '_', str(label)).strip('._-')[:48] or 'logs'
    times = [re.sub('[^0-9]', '', str(body.get(field) or ''))[:14] or 'all' for field in ('from', 'to')]
    suffix = '_context' if body['scope'] == 'context' else ''
    job = dict(id=task_id, owner=user.pk, source=source.pk, state='queued', index=index, query=query,
               order=order, format=fmt, done=0, total=None, error='', size=0,
               filename=f'{label}_{times[0]}_{times[1]}{suffix}.{fmt}')
    # 两个全局槽位，崩溃后租约自动失效；队列中只传随机任务编号。
    for slot in ('log-slot:0', 'log-slot:1'):
        if cache.add(slot, task_id, LEASE):
            job['slot'] = slot
            break
    else:
        return ErrorResponse(msg='已有两个日志任务在导出，请稍后重试')
    save(job)
    try:
        run_export.apply_async(args=[task_id], expires=LEASE, retry=False)
    except Exception:
        cache.delete_many([key(task_id), slot])
        return ErrorResponse(msg='无法提交任务，请检查后台队列')
    cache.set(recent, [task_id] + cache.get(recent, [])[:19], RETENTION + LEASE)
    return DetailResponse(data=public(job))
