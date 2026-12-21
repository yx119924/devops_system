# -*- coding: utf-8 -*-
"""构建台账服务层：写入 / 回填 / 清理。

它解决什么问题
--------------
Jenkins 只认登录凭据。全站共用 `JenkinsServer.username`（通常是 jenkins 管理员
账号），所以 Jenkins 的 Console 永远是「Started by user jenkins」，
几百个 Job 分不出是哪个同事点的。**真正点按钮的人只存在这张表里。**

为什么要单独一层
----------------
触发 Jenkins 构建有**两条完全独立的通路**：

  1. `jenkins/views/jenkins.py::JenkinsServerViewSet.build`  —— 构建发布页点按钮
  2. `release/engine.py::_exec_build`                        —— 流水线的「构建」节点

第 2 条是自己在 engine 里又实现了一遍 `_jenkins_trigger`/`_jenkins_last_build` 的，
根本不会经过第 1 条。任何一处漏写，台账就是残的 —— 而漏掉的通常正是
"看起来不相关的那一处"。两边都必须调 `record_build()`。

  验证方法：`grep -rn 'record_build(' dvadmin/ --include=*.py`
           必须恰好命中 **2 个调用点**（+1 个定义）。

build_number 怎么对上号（★ 准确性的命门）
------------------------------------------
触发响应只有一个 `Location: .../queue/item/1234/`。**不能拿 `lastBuild` 反查** ——
两个人 30 秒内点同一个 Job，先触发的那条会拿到后一个的构建号，台账就张冠李戴了。

正确链条（也是 Jenkins 官方唯一可靠的方式）：

    POST /job/x/build          →  Location: /queue/item/1234/
    GET  /queue/item/1234/api/json  →  executable.number = 567
    GET  /job/x/567/api/json        →  building / result / duration / timestamp

队列项被清理后，在同一服务器、同一 Job 的历史构建里按 queueId 找回构建号。
仅当台账本身没有队列号时，才允许用有限时间窗口和提交参数辅助匹配。
"""
import logging
import re
from datetime import datetime, timedelta
from urllib.parse import quote

import requests
from django.utils import timezone

from dvadmin.jenkins.models import (
    BUILD_FINAL_STATUS,
    JenkinsBuildRecord,
)

logger = logging.getLogger(__name__)

# Jenkins 队列号：Location 形如 http://host/queue/item/1234/
QUEUE_ID_RE = re.compile(r'/queue/item/(\d+)')

# Jenkins 的 result → 平台状态。一一对应，不做归并：
# UNSTABLE（用例有失败但制品已产出）与 FAILURE 在发布场景下含义完全不同。
RESULT_TO_STATUS = {
    'SUCCESS': 'success',
    'FAILURE': 'failure',
    'ABORTED': 'aborted',
    'UNSTABLE': 'unstable',
    'NOT_BUILT': 'not_built',
}

# 不再向 Jenkins 查询的状态：终态 + unknown（unknown 是"人工核对"档，重试只会更乱）
SYNC_SKIP_STATUS = tuple(BUILD_FINAL_STATUS) + ('unknown',)

# 台账保留天数（用户在 2026-12-07 定的：90 天自动清，不永久保留）
RETENTION_DAYS = 90

# 回填时最多回溯多少天的非终态记录
SYNC_LOOKBACK_DAYS = 7

HTTP_TIMEOUT = (5, 15)          # (连接, 读取)
HISTORY_PAGE_SIZE = 30
HISTORY_MAX_PAGES = 3
NO_QUEUE_WINDOW_MS = 120_000


# ---------------------------------------------------------------------------
# 内部小工具
# ---------------------------------------------------------------------------
def _auth(source):
    """Basic Auth。延迟 import 避免与 views 循环依赖（views 会 import 本模块）。"""
    from dvadmin.jenkins.views.jenkins import jenkins_auth
    return jenkins_auth(source)


def _jpath(job):
    """``dev/中心/backend`` → ``/job/dev/job/中心/job/backend``。

    ★ 与 `jenkins/views/jenkins.py::_jenkins_path`、
      `release/engine.py::_jenkins_path` **同口径**（嵌套 folder 每层都要 /job/）。
      三处实现并存是既有事实（后两者各自独立），验证脚本里有一条断言
      专门比对三处的输出，防漂移。
    """
    parts = str(job).split('/')
    if any(p in ('', '.', '..') or '\\' in p for p in parts):
        raise ValueError('Job 路径包含非法路径段')
    return '/job/' + '/job/'.join(parts)


def parse_queue_id(queue_url):
    """从 Location 里取队列号；取不到返回 None（不影响触发是否成功）。"""
    if not queue_url:
        return None
    m = QUEUE_ID_RE.search(str(queue_url))
    if not m:
        return None
    try:
        return int(m.group(1))
    except (TypeError, ValueError):
        return None


def _base_url(source):
    return (getattr(source, 'url', '') or '').strip().rstrip('/')


def job_url(source, job, number=None):
    """给用户点的 Jenkins 深链（带具体 build 号）。"""
    base = _base_url(source)
    if not base:
        return ''
    try:
        path = quote(_jpath(job), safe='/')
    except ValueError:
        return ''
    url = base + path
    if number:
        url += '/%s/' % number
    return url[:500]


def user_label(user):
    """人名的可读标签，优先姓名，退回账号。"""
    if user is None or not getattr(user, 'pk', None):
        return ''
    name = (getattr(user, 'name', '') or '').strip()
    name = name or (getattr(user, 'username', '') or '').strip()
    return name[:64]


def client_ip(request):
    """取真实来源 IP。nginx 反代后 REMOTE_ADDR 是网关地址，优先 X-Forwarded-For。"""
    if request is None:
        return ''
    meta = getattr(request, 'META', {}) or {}
    xff = (meta.get('HTTP_X_FORWARDED_FOR') or '').split(',')[0].strip()
    return (xff or meta.get('REMOTE_ADDR') or '')[:64]


def sees_all_records(user):
    """该用户能否看到**全部**构建台账。

    超管 / 运维 → True；其余 → 只看自己触发的。判据复用 `is_asset_admin`
    （= 超管 or 持有 `server:Create/Update/Delete` 任一按钮），与
    `bastion/access.py`、`bastion/credential_scope.py` 保持同一口径。

    ★ 为什么不用 DVAdmin 自带的「仅本人」数据级权限（data_range=0）
      它是 `filter(creator=user, dept_belong_id=user_dept_id)`，而台账写入时
      **没有设置 `dept_belong_id`**（`record_build` 只写 `creator`）⇒ 用它会让
      所有人（包括管理员）都查不到记录。所以可见范围在这里显式实现。
    """
    if user is None or not getattr(user, 'pk', None):
        return False
    if getattr(user, 'is_superuser', False):
        return True
    try:
        from dvadmin.bastion.access import is_asset_admin
        return bool(is_asset_admin(user))
    except Exception:                                              # noqa: BLE001
        # 判不出来就退回"只看自己" —— 可见范围宁可窄，不能默认放开
        logger.warning('判定运维身份失败，按"只看自己"处理', exc_info=True)
        return False


def _ts_to_dt(ms):
    """Jenkins 的 timestamp 是毫秒 epoch。

    ★ 项目 `USE_TZ = False`，`datetime.fromtimestamp()` 返回的正是本地 naive 时间，
      与库里其他 datetime 同口径（直接存，不做 UTC 换算）。
    """
    if not ms:
        return None
    try:
        return datetime.fromtimestamp(int(ms) / 1000.0)
    except (TypeError, ValueError, OSError):
        return None


# ---------------------------------------------------------------------------
# 写入
# ---------------------------------------------------------------------------
def record_build(source, job, *, parameters=None, user=None, source_type='page',
                 queue_url='', request=None, pipeline_run_id=None):
    """写一条台账。**任何异常都吞掉** —— 记账失败不能把发版带崩。

    返回值：成功的 `JenkinsBuildRecord`，失败返回 None。
    """
    try:
        # ★ 303 合并请求的 Location 指向**已存在**的队列项：同一 queue_id 只能有一行台账，
        #   否则「Jenkins 没新建构建，台账却多出一条」—— 看板/记录与实际构建数对不上。
        qid = parse_queue_id(queue_url)
        if qid is not None:
            dup_qs = JenkinsBuildRecord.objects.filter(queue_id=qid)
            if getattr(source, 'pk', None):
                dup_qs = dup_qs.filter(server_id=source.pk)
            exist = dup_qs.first()
            if exist is not None:
                logger.info('重复触发已被 Jenkins 合并（queue_id=%s），沿用已有台账记录', qid)
                return exist
        rec = JenkinsBuildRecord.objects.create(
            server=source if getattr(source, 'pk', None) else None,
            server_name=((getattr(source, 'name', '') or '')[:64]),
            job_full_path=str(job)[:255],
            job_url=job_url(source, job),
            queue_id=parse_queue_id(queue_url),
            queue_url=(queue_url or '')[:500],
            parameters=parameters if isinstance(parameters, dict) else {},
            trigger_user_name=user_label(user),
            trigger_source=source_type if source_type in ('page', 'pipeline') else 'page',
            trigger_ip=client_ip(request),
            pipeline_run_id=pipeline_run_id or None,
            status='pending',
            creator=user if getattr(user, 'pk', None) else None,
            # ★ modifier 的语义是 **user.id**，不是姓名也不是账号。
            #   `CustomModelSerializer.get_modifier_name()` 拿它当主键查
            #   `Users.objects.filter(id=instance.modifier)`；写人名不会在写入时报错，
            #   而是在**列表序列化**时抛 `Field 'id' expected a number but got '刘世宏'`
            #   —— 表现为"构建触发成功、台账页打不开"。2026-12-07 实测踩到。
            modifier=str(user.pk) if getattr(user, 'pk', None) else None,
        )
    except Exception:                                              # noqa: BLE001
        logger.exception('写构建台账失败（job=%s），已跳过，不影响构建本身', job)
        return None

    # 顺手清过期：一条 DELETE，空集几乎零成本；这样不需要任何定时任务
    try:
        purge_expired()
    except Exception:                                              # noqa: BLE001
        logger.warning('清理过期构建记录失败', exc_info=True)

    return rec


def purge_expired(days=None):
    """删除超过保留期的台账。返回删除条数。

    ★ 刻意不做定时任务：项目 celery 镜像有坑（缺 paramiko 未重建），
      而"每次写入顺手删一批"已经够用 —— 没有新构建就不会增长，不需要清理。
    """
    days = RETENTION_DAYS if days is None else days
    cutoff = timezone.now() - timedelta(days=days)
    deleted, _ = JenkinsBuildRecord.objects.filter(create_datetime__lt=cutoff).delete()
    if deleted:
        logger.info('清理 %s 天前的构建台账：%d 条', days, deleted)
    return deleted


# ---------------------------------------------------------------------------
# 回填
# ---------------------------------------------------------------------------
def _get_json(session, url, auth, tree):
    resp = session.get(url, auth=auth, params={'tree': tree},
                       timeout=HTTP_TIMEOUT, allow_redirects=False)
    if resp.status_code != 200:
        return None, resp.status_code
    try:
        return resp.json(), 200
    except ValueError:
        return None, resp.status_code


def _fetch_queue(session, base, auth, queue_id):
    """队列详情。返回 (dict|None, http_code)。404 = Jenkins 已清理该队列项。"""
    return _get_json(session, '%s/queue/item/%s/api/json' % (base, queue_id), auth,
                     'executable[number,url],cancelled,why')


def _fetch_build(session, base, auth, jpath, number):
    return _get_json(session, '%s%s/%s/api/json' % (base, jpath, number), auth,
                     'number,building,result,duration,timestamp,url')


def _fetch_recent_builds(session, base, auth, jpath, start=0):
    tree = 'builds[number,queueId,timestamp,duration,result,building]{%d,%d}' % (
        start, start + HISTORY_PAGE_SIZE)
    body, _ = _get_json(session, '%s%s/api/json' % (base, jpath), auth, tree)
    builds = body.get('builds') if isinstance(body, dict) else None
    if not isinstance(builds, list) or not all(isinstance(b, dict) for b in builds):
        return None  # 查询异常不可当作查无匹配，留给下一轮重试
    return builds


def _apply_build(rec, info, source=None):
    """把 Jenkins 的 build 详情写进记录。返回是否发生变化。

    ★ 判断顺序：**先看 `building`，再看 `result`**（2026-12-08 修，事故级）
      Jenkins Pipeline 的 stages 一跑完就把 `result` 写成 `SUCCESS`，但后面的
      `post` 块（通知 / 归档 / 清理）**还在执行** —— 此时 `building=true`、`duration=0`。
      若按 `result` 先定终态，会把"还在收尾"的构建判成成功；而 `success` 属
      `SYNC_SKIP_STATUS`（终态），后续 sync 不再刷新 ⇒ **误判永不纠正**。
      实测现场：23 条台账里 5 条（22%）都是这么错的，#54 更像一条绿色假成功。
    """
    changed = False
    number = info.get('number')
    if number is not None and rec.build_number != number:
        rec.build_number = int(number)
        changed = True

    building = bool(info.get('building'))
    result = (info.get('result') or '').upper()

    started = _ts_to_dt(info.get('timestamp'))
    if started and rec.started_at != started:
        rec.started_at = started
        changed = True

    if building:
        # 构建没结束：只推进到 running。
        # ★ 绝不写 result_raw / duration_ms / finished_at —— 那三个只在终态有意义，
        #   提前写进去就等于给了"成功"的外观，而终态之后不会再被纠正。
        if rec.status != 'running':
            rec.status = 'running'
            changed = True
    elif result:
        if rec.result_raw != result:
            rec.result_raw = result
            changed = True
        new_status = RESULT_TO_STATUS.get(result, 'unknown')
        if rec.status != new_status:
            rec.status = new_status
            changed = True

        duration = info.get('duration')
        if duration:
            if rec.duration_ms != int(duration):
                rec.duration_ms = int(duration)
                changed = True
            # 结束时间 = 开始 + 耗时（Jenkins 不直接给 finish 时间戳）
            if rec.started_at:
                finished = rec.started_at + timedelta(milliseconds=int(duration))
                if rec.finished_at != finished:
                    rec.finished_at = finished
                    changed = True
        elif rec.finished_at is None:
            # ★ 不变式：**终态必须有结束时间**。
            #   否则「success 但 finished_at 为空」跟"提前判成功"看不出区别，
            #   清理与巡检都没法用它判断数据是否可信。
            #   Jenkins 偶尔不返回 duration（极短构建），用当前时刻兜底并注明来源。
            rec.finished_at = timezone.now()
            note = 'Jenkins 未返回耗时，结束时间按入库时刻估算'
            rec.description = ('%s；%s' % (rec.description, note)) if rec.description else note
            changed = True

    # ★ 用调用方传入的 source，避免 rec.server 触发 N+1 查询
    source = source if source is not None else rec.server
    if source is not None:
        fresh_url = job_url(source, rec.job_full_path, rec.build_number)
        if fresh_url and rec.job_url != fresh_url:
            rec.job_url = fresh_url
            changed = True

    return changed


def apply_build_info(rec, info, source=None):
    """把一次 Jenkins build 详情落到记录并保存。

    供流水线的「构建」节点使用：它本来就同步等到了结果，直接用手里这份数据
    落盘，不必再发一次 HTTP 去查。
    """
    changed = _apply_build(rec, info or {}, source)
    rec.last_sync_at = timezone.now()
    rec.save()
    return changed


def _fallback_match(session, base, auth, rec, source=None):
    """有队列号时绝不按时间认领别的构建。返回 False 表示稍后重试。"""
    def unresolved(reason):
        rec.status = 'unknown'
        rec.description = '%s，请到 Jenkins 人工核对' % reason
        rec.last_sync_at = timezone.now()
        rec.save(update_fields=['status', 'description', 'last_sync_at', 'update_datetime'])
        return True

    jpath = _jpath(rec.job_full_path)
    if rec.queue_id:
        # 在有限历史范围内核对唯一性；翻页期间有新构建时，同一构建可能重复出现。
        matches = {}
        builds = _fetch_recent_builds(session, base, auth, jpath)
        for page in range(1, HISTORY_MAX_PAGES + 1):
            if builds is None:
                return False
            for build in builds:
                if build.get('queueId') == rec.queue_id:
                    matches[build.get('number')] = build
            if len(matches) > 1:
                return unresolved('队列号 %s 对应多条构建' % rec.queue_id)
            if len(builds) < HISTORY_PAGE_SIZE or page == HISTORY_MAX_PAGES:
                break
            builds = _fetch_recent_builds(session, base, auth, jpath, page * HISTORY_PAGE_SIZE)
        if not matches:
            checked = (page - 1) * HISTORY_PAGE_SIZE + len(builds)
            return unresolved('最近 %d 条构建中未找到队列号 %s' % (checked, rec.queue_id))
        match = next(iter(matches.values()))
        basis = '队列号 %s' % rec.queue_id
    else:
        if not rec.create_datetime:
            return unresolved('缺少队列号和触发时间')
        triggered = int(rec.create_datetime.timestamp() * 1000)
        lower, upper = triggered - 5000, triggered + NO_QUEUE_WINDOW_MS
        # 窗口尚未结束时，当前的唯一候选可能是紧邻本次触发的上一次构建。
        if int(timezone.now().timestamp() * 1000) <= upper:
            return False
        if not rec.parameters:
            return unresolved('缺少队列号和可核对的构建参数')
        builds = _fetch_recent_builds(session, base, auth, jpath)
        if builds is None:
            return False
        candidates = [b for b in builds if lower <= (b.get('timestamp') or 0) <= upper]
        if len(builds) >= HISTORY_PAGE_SIZE and all((b.get('timestamp') or 0) >= lower
                                                    for b in builds):
            return unresolved('缺少队列号，近期构建未覆盖完整匹配时段')
        if len(candidates) != 1:
            return unresolved('缺少队列号，匹配时段内有 %d 条构建' % len(candidates))
        match = candidates[0]
        if not match.get('number'):
            return unresolved('候选构建缺少构建号')
        # 只查唯一候选的参数，不批量拉取历史参数，也不把参数值写进备注。
        detail, _ = _get_json(session, '%s%s/%s/api/json' % (base, jpath, match['number']),
                              auth, 'actions[parameters[name,value]]')
        if not isinstance(detail, dict):
            return False
        values = {p['name']: p['value'] for action in detail.get('actions') or []
                  for p in action.get('parameters') or [] if 'name' in p and 'value' in p}
        if any(k not in values or str(values[k]) != str(v) for k, v in rec.parameters.items()):
            return unresolved('缺少队列号，候选构建参数不匹配')
        basis = '触发时间及构建参数'

    if not match.get('number'):
        return unresolved('匹配结果缺少构建号')
    rec.description = '通过%s匹配到构建 #%s' % (basis, match['number'])
    apply_build_info(rec, match, source)
    return True


def _sync_one(session, base, auth, rec, source=None):
    """同步一条记录。返回 'updated' / 'skipped' / 'error'。"""
    changed = False

    # 1) 还没拿到构建号 → 先查队列
    if rec.build_number is None:
        if rec.queue_id:
            queue, code = _fetch_queue(session, base, auth, rec.queue_id)
            if code == 404:
                # 队列被清理：走兜底匹配（可能标 unknown 并终结）
                if _fallback_match(session, base, auth, rec, source):
                    return 'updated'
                rec.last_sync_at = timezone.now()
                rec.save()
                return 'skipped'
            if not queue:
                rec.last_sync_at = timezone.now()
                rec.save()
                return 'skipped'

            if queue.get('cancelled'):
                rec.status = 'aborted'
                rec.result_raw = 'ABORTED'
                rec.description = '构建在队列中被取消（%s）' % (queue.get('why') or '无原因说明')
                rec.last_sync_at = timezone.now()
                rec.finished_at = rec.finished_at or timezone.now()
                rec.save(update_fields=['status', 'result_raw', 'description', 'finished_at',
                                        'last_sync_at', 'update_datetime'])
                return 'updated'

            executable = queue.get('executable') or {}
            number = executable.get('number')
            if not number:
                # 还在排队（等执行器/等上游任务），保持 pending
                if rec.status != 'pending':
                    rec.status = 'pending'
                    changed = True
                why = (queue.get('why') or '')[:200]
                if why and rec.description != why:
                    rec.description = why
                    changed = True
                rec.last_sync_at = timezone.now()
                changed = True
                rec.save()
                return 'updated' if changed else 'skipped'

            rec.build_number = int(number)
            changed = True
        else:
            # 没有队列号（如 403 重试成功的分支、或历史数据）：直接兜底匹配
            if _fallback_match(session, base, auth, rec, source):
                return 'updated'
            rec.last_sync_at = timezone.now()
            rec.save()
            return 'skipped'

    # 2) 有构建号 → 查详情
    info, code = _fetch_build(session, base, auth, _jpath(rec.job_full_path), rec.build_number)
    if not info:
        if code == 404:
            rec.status = 'unknown'
            rec.description = 'Jenkins 上找不到 #%s（可能已被清理），请人工核对' % rec.build_number
            rec.last_sync_at = timezone.now()
            rec.save(update_fields=['status', 'description', 'last_sync_at', 'update_datetime'])
            return 'updated'
        rec.last_sync_at = timezone.now()
        rec.save()
        return 'skipped'

    if _apply_build(rec, info, source):
        changed = True
    rec.last_sync_at = timezone.now()
    rec.save()
    return 'updated' if changed else 'skipped'


def sync_records(ids=None, limit=30, budget_seconds=8.0, only_creator=None):
    """回填非终态记录。前端列表页打开/轮询时调用。

    ``only_creator``：传 User 时只刷该用户自己触发的记录。普通账号调 sync 时
    必须传它 —— 否则一个只能看自己记录的人，能通过轮询把**别人**的记录推进状态。

    ★ 为什么要预算（budget_seconds）
      全站只有 4 个 uvicorn worker（`docker_start.sh:5 --workers 4`），
      一次 sync 若卡 30 秒，等于吃掉 1/4 的并发能力。超预算就停，
      剩下的下一轮再刷 —— 反正前端每 30 秒会再来一次。

    ★ 为什么分两批
      先刷「最近 10 分钟内」的（保证刚点的构建立刻有反馈），
      再刷更老的（补齐历史欠账）。只刷一批的话，积压会把新记录挤到后面。
    """
    stats = {'checked': 0, 'updated': 0, 'skipped': 0, 'errors': [], 'truncated': False,
             'remaining': 0}
    now = timezone.now()

    if ids:
        # 指定了 id（详情页「刷新本条」）：直接刷这批，不参与分批，
        # 否则刚触发的那条会被「最近 10 分钟」批次挤掉。
        qs = JenkinsBuildRecord.objects.select_related('server').filter(pk__in=list(ids)[:limit])
        if only_creator is not None:
            qs = qs.filter(creator=only_creator)
        queue = list(qs)
        stats['remaining'] = 0
    else:
        # ★ select_related：一条记录一次 server 查询会变成 N+1（30 条就要 30 次）
        base_qs = JenkinsBuildRecord.objects.select_related('server').exclude(
            status__in=SYNC_SKIP_STATUS).filter(
            create_datetime__gte=now - timedelta(days=SYNC_LOOKBACK_DAYS))
        if only_creator is not None:
            base_qs = base_qs.filter(creator=only_creator)

        recent = list(base_qs.filter(create_datetime__gte=now - timedelta(minutes=10))
                      .order_by('create_datetime')[:limit])
        old = list(base_qs.filter(create_datetime__lt=now - timedelta(minutes=10))
                   .order_by('create_datetime')[:max(0, limit - len(recent))])
        queue = recent + old
        stats['remaining'] = max(0, base_qs.count() - len(queue))

    if not queue:
        return stats

    deadline = timezone.now().timestamp() + budget_seconds
    sessions = {}          # server_id -> (session, base, auth)；同服务器复用连接

    for rec in queue:
        if timezone.now().timestamp() > deadline:
            stats['truncated'] = True
            break
        stats['checked'] += 1
        sid = rec.server_id
        if sid not in sessions:
            source = rec.server
            if source is None or not _base_url(source):
                stats['skipped'] += 1
                continue
            sessions[sid] = (requests.Session(), _base_url(source), _auth(source), source)
        session, base, auth, source = sessions[sid]
        try:
            outcome = _sync_one(session, base, auth, rec, source)
            if outcome == 'updated':
                stats['updated'] += 1
            else:
                stats['skipped'] += 1
        except ValueError as exc:                                  # 非法 job 路径
            stats['errors'].append('%s：%s' % (rec.job_full_path, exc))
        except Exception as exc:                                   # noqa: BLE001
            logger.warning('回填构建记录失败 id=%s job=%s', rec.pk, rec.job_full_path, exc_info=True)
            stats['errors'].append('%s：%s' % (rec.job_full_path, exc))

    for (session, _b, _a, _s) in sessions.values():
        try:
            session.close()
        except Exception:                                          # noqa: BLE001
            pass

    # 错误列表别无限长，前端只用来提示
    stats['errors'] = stats['errors'][:5]
    return stats
