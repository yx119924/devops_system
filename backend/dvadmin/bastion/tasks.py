# -*- coding: utf-8 -*-
"""
堡垒机会话对账（进程外兜底）

为什么必须有这一层：
    Web SSH 的收尾入口只有一个 —— consumers.SshConsumer.disconnect()。而 uvicorn
    优雅退出实测只要 5 秒（2026-12-09 15:35:32 最后活动 → 15:35:37 新进程起来），
    consumer 里 `await asyncio.to_thread(_close_session)` 赶不上事件循环关闭，
    DB 那一笔 status='closed' 就丢了；worker 崩溃 / OOM 同理。
    调 stop_grace_period 治不了 —— 时间从来够，是路径不通。

⇒ 唯一可靠的做法是不依赖任何进程活着：周期性扫 active 记录收成 closed。
   判定口径与在线守卫共用 session_guard，绝不另写一套（否则两边会互相打架）。

结束时刻的取值优先级见 session_guard.judge_stale：优先录像文件 mtime。
"""
import os
from datetime import datetime, timedelta

from celery import shared_task
from django.conf import settings
from django.utils import timezone

from dvadmin.bastion import session_guard
from dvadmin.bastion.models import SessionRecord


def _configured_timeout():
    return session_guard.normalize_timeout(
        getattr(settings, 'BASTION_SSH_IDLE_TIMEOUT', session_guard.DEFAULT_IDLE_TIMEOUT))


def _cast_path(session_id):
    base = getattr(settings, 'MEDIA_ROOT', '/backend/media')
    return os.path.join(str(base), 'sessions', f'{session_id}.cast')


def _to_local(ts):
    """时间戳 → 与项目时区口径一致的时间。

    USE_TZ=False（本项目现状）下 timezone.now() 是 naive 本地时间，与
    datetime.fromtimestamp() 同一口径，可直接比较；若将来开启 USE_TZ，
    这里补上 tzinfo 即可，判定逻辑不用动。
    """
    dt = datetime.fromtimestamp(ts)
    if timezone.is_aware(timezone.now()):
        dt = timezone.make_aware(dt)
    return dt


def _last_active_at(session_id):
    """录像文件的 mtime = 最后一次输入/输出的落盘时刻。

    这是"最后一次真实活动"最硬的证据：`_append_cast` 每次输入/输出都以追加方式
    打开文件，mtime 必然刷新。2026-12-09 id=37 就是靠它还原到秒（15:35:32）。
    文件不存在 / 读不到时返回 None，由 judge_stale 回退到 start + 阈值。
    """
    try:
        path = _cast_path(session_id)
        if os.path.isfile(path):
            return _to_local(os.path.getmtime(path))
    except Exception:
        pass
    return None


def sweep_stale_sessions_impl(timeout=None, dry_run=False):
    """核心实现：celery 任务与管理命令共用同一份，避免两处口径漂移。"""
    timeout = _configured_timeout() if timeout is None else session_guard.normalize_timeout(timeout)
    if timeout <= 0:
        return {'skipped': 'idle timeout disabled', 'checked': 0, 'closed': 0, 'items': []}

    now = timezone.now()
    deadline = now - timedelta(seconds=timeout)
    # 粗筛：建立不足阈值的会话不可能"空闲满阈值"，直接排除，避免全表扫
    candidates = SessionRecord.objects.filter(status='active', start_time__lt=deadline)
    checked = candidates.count()

    closed, items = 0, []
    for record in candidates.iterator():
        done, end_time, reason = session_guard.judge_stale(
            record.start_time, _last_active_at(record.pk), timeout, now)
        if not done:
            continue
        duration = session_guard.duration_of(record.start_time, end_time)
        items.append({
            'id': record.pk,
            'ip': record.ip,
            'start_time': str(record.start_time),
            'end_time': str(end_time),
            'duration': duration,
            'reason': reason,
        })
        if dry_run:
            continue
        # ★ 只写这三个字段：不碰 modifier（CoreModel.modifier 语义是 user.id，
        #   写姓名不报错但列表序列化会 500，铁律 #42），也不动 update_datetime。
        record.end_time = end_time
        record.duration = duration
        record.status = 'closed'
        record.save(update_fields=['end_time', 'duration', 'status'])
        closed += 1

    return {
        'checked': checked,
        'closed': closed,
        'dry_run': bool(dry_run),
        'timeout': timeout,
        'items': items,
    }


@shared_task(name='dvadmin.bastion.tasks.sweep_stale_sessions')
def sweep_stale_sessions(dry_run=False):
    """供 CELERY_BEAT_SCHEDULE 每 5 分钟调用（见 settings.py）。"""
    try:
        result = sweep_stale_sessions_impl(dry_run=dry_run)
    except Exception as exc:  # 对账失败不许把 beat 带崩
        print(f'[会话对账] 失败：{exc}', flush=True)
        return {'error': str(exc)}
    if result.get('closed'):
        print(f'[会话对账] 收掉 {result["closed"]} 条超时 active 会话：'
              f'{[i["id"] for i in result["items"]]}', flush=True)
    return result
