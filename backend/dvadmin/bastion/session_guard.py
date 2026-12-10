# -*- coding: utf-8 -*-
"""
Web SSH 会话空闲判定与结束时刻解析（纯标准库，不依赖 Django）

抽成独立模块的唯一目的是**可离线验证**：consumers.py 依赖 channels/paramiko、
tasks.py 依赖 Django ORM，两者都没法在验证台里直接 import；而下面两条口径
恰恰最容易写错 ——
  1) 空闲必须「无输入 **且** 无输出」（挂 `tail -f` 有输出，不许算空闲）
  2) 结束时刻优先用录像文件 mtime（cast 每次输入/输出都追加并刷 mtime），
     取不到才回退 start + 阈值

★ 两个调用方（在线守卫 `SshConsumer._idle_watch` / 定时对账 `tasks.sweep_stale_sessions`）
必须共用本模块的判定，否则会出现「在线守卫刚判它活着、对账任务把它收掉」的互杀。
"""
from datetime import timedelta

DEFAULT_IDLE_TIMEOUT = 1800  # 秒；30 分钟
WATCH_INTERVAL_MIN = 5
WATCH_INTERVAL_MAX = 30


def normalize_timeout(value):
    """配置值归一成 int 秒。

    非法 / 负数回落到默认值；**0 表示关闭**（不是"立即超时"）——留这条是为了
    万一某个场景真的需要长挂连接，改个环境变量就能关掉，不用回滚代码。
    """
    if value is None:
        return DEFAULT_IDLE_TIMEOUT
    try:
        n = int(value)
    except (TypeError, ValueError):
        return DEFAULT_IDLE_TIMEOUT
    if n < 0:
        return DEFAULT_IDLE_TIMEOUT
    return n


def is_idle(last_input, last_output, timeout, now):
    """双向静默才算空闲。

    只判"无输入"是错的：`tail -f` / `top` / 长时间编译这类场景手不动但有输出，
    按无输入判会把正在用的会话掐掉。取两者较大值当参考时刻。
    """
    timeout = normalize_timeout(timeout)
    if timeout <= 0:
        return False
    return (now - max(last_input, last_output)) >= timeout


def watch_interval(timeout):
    """巡检间隔：不小于 5s（别空转），不大于 30s（别让超时判得太晚），且不超过阈值本身。"""
    timeout = normalize_timeout(timeout)
    if timeout <= 0:
        return WATCH_INTERVAL_MAX
    return max(WATCH_INTERVAL_MIN, min(WATCH_INTERVAL_MAX, timeout))


def judge_stale(start_time, last_active, timeout, now):
    """对账判定：返回 (是否该收, 结束时刻, 依据)。

    依据取值：
      'disabled'           —— timeout=0，功能关闭，一律不动
      'still_active'       —— 还有活动（或还没到阈值），不准动
      'cast_mtime'         —— 录像停在 last_active，用它当结束时刻（最准，能到秒）
      'start_plus_timeout' —— 没有录像文件，回退 start + 阈值（属估算，不代表真实断开时刻）
    """
    timeout = normalize_timeout(timeout)
    if timeout <= 0:
        return False, None, 'disabled'

    deadline = now - timedelta(seconds=timeout)

    if last_active is not None:
        # 时钟回拨等异常场景下 mtime 可能早于 start，夹住，别让时长变成负数
        ref = last_active if last_active >= start_time else start_time
        if ref > deadline:
            return False, None, 'still_active'
        return True, ref, 'cast_mtime'

    if start_time > deadline:
        return False, None, 'still_active'
    return True, start_time + timedelta(seconds=timeout), 'start_plus_timeout'


def duration_of(start_time, end_time):
    """时长（秒），永不为负。"""
    if not start_time or not end_time:
        return 0
    return max(0, int((end_time - start_time).total_seconds()))
