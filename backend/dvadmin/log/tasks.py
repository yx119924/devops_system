"""每批只保留一页 ES 命中，只有通过精确计数校验的文件才可下载。"""
import logging
import re
import time
from contextlib import ExitStack
from zipfile import ZipFile, ZIP_DEFLATED

import requests
from celery import shared_task
from django.core.cache import cache

from .export import DIRECTORY, LEASE, RETENTION, ExportError, checked, key, save
from .models import ElasticsearchSource
from .views.source import _log_row

logger = logging.getLogger(__name__)


def heartbeat(job):
    if cache.get(job['slot']) != job['id'] or not cache.touch(job['slot'], LEASE):
        raise ExportError('任务已超时，请重新导出')
    save(job)


def write_pages(session, base, job, stream):
    response = session.post(f"{base}/{job['index']}/_pit", params={'keep_alive': '2m'}, timeout=30)
    response.raise_for_status()
    opened = response.json()
    pit = opened['id']
    try:
        checked(opened)
        order = job['order']
        dsl = {'query': job['query'], 'size': 2000, 'track_total_hits': True,
               'sort': [{'@timestamp': {'order': order, 'unmapped_type': 'date'}},
                        {'log.offset': {'order': order, 'missing': '_last', 'unmapped_type': 'long'}},
                        {'_shard_doc': order}]}
        while True:
            dsl['pit'] = {'id': pit, 'keep_alive': '2m'}
            result = session.post(base + '/_search', json=dsl, timeout=45,
                                  params={'allow_partial_search_results': 'false'})
            result.raise_for_status()
            page = result.json()
            pit = page.get('pit_id') or pit
            checked(page)
            hits = page['hits']
            if job['total'] is None:
                total = hits['total']
                if total['relation'] != 'eq':
                    raise ExportError('无法确认完整命中数')
                job['total'] = total['value']
                if not job['total']:
                    raise ExportError('当前条件没有可导出的日志')
                dsl['track_total_hits'] = False
            if not hits['hits']:
                break
            cursor = hits['hits'][-1]['sort']
            if cursor == dsl.get('search_after'):
                raise ExportError('分页游标没有前进，请重试')
            for hit in hits['hits']:
                row = _log_row(hit)
                line = (f"{row['timestamp']} [{row['host']}] [{row['service']}] "
                        f"{str(row['level']).upper()} {row['message']}")
                stream.write((line if line.endswith('\n') else line + '\n').encode('utf-8'))
            job['done'] += len(hits['hits'])
            heartbeat(job)
            if job['done'] >= job['total']:
                break
            dsl['search_after'] = cursor
        if job['done'] != job['total']:
            raise ExportError('导出条数与快照不符，已丢弃不完整文件')
    finally:
        try:
            session.delete(base + '/_pit', json={'id': pit}, timeout=10).raise_for_status()
        except requests.RequestException:
            logger.warning('关闭日志快照失败，等待自动过期，任务 %s', job['id'])


@shared_task(ignore_result=True)
def run_export(task_id):
    job = cache.get(key(task_id))
    if not job or job['state'] != 'queued' or cache.get(job['slot']) != task_id:
        return
    path = DIRECTORY / task_id
    partial = path.with_suffix('.part')
    try:
        job['state'] = 'running'
        heartbeat(job)
        source = ElasticsearchSource.objects.get(pk=job['source'], status=1)
        DIRECTORY.mkdir(mode=0o700, exist_ok=True)
        with ExitStack() as stack:
            session = stack.enter_context(requests.Session())
            session.auth = source.get_auth()
            if job['format'] == 'zip':
                archive = stack.enter_context(ZipFile(partial, 'x', compression=ZIP_DEFLATED))
                stream = stack.enter_context(archive.open(job['filename'][:-4] + '.log', 'w', force_zip64=True))
            else:
                stream = stack.enter_context(partial.open('xb'))
            write_pages(session, source.url.strip().rstrip('/'), job, stream)
        partial.replace(path)
        job.update(state='ready', size=path.stat().st_size)
    except Exception as exc:
        logger.warning('日志导出失败，任务 %s，原因 %s', task_id, type(exc).__name__)
        message = 'ES 请求失败，请检查数据源、快照权限及连接' if isinstance(exc, requests.RequestException) else '导出失败，请检查数据源和磁盘空间'
        job.update(state='failed', error=str(exc) if isinstance(exc, ExportError) else message)
        partial.unlink(missing_ok=True)
    finally:
        job.pop('query', None)
        save(job)
        if cache.get(job['slot']) == task_id:
            cache.delete(job['slot'])


@shared_task(ignore_result=True)
def expire_exports():
    if not DIRECTORY.is_dir():
        return
    for path in DIRECTORY.iterdir():
        if not re.fullmatch(r'[0-9a-f]{32}(?:\.part)?', path.name) or path.is_symlink():
            continue
        try:
            ttl = 2 * LEASE if path.suffix == '.part' else RETENTION
            if path.is_file() and path.stat().st_mtime < time.time() - ttl:
                path.unlink(missing_ok=True)
        except OSError:
            logger.warning('清理过期日志失败，任务 %s', path.name)
