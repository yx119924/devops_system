# -*- coding: utf-8 -*-
"""
手动修台账：把空闲超时的 Web SSH 会话（status=active）收成「已结束」

与 celery 的周期性对账共用 tasks.sweep_stale_sessions_impl，判定口径完全一致
（session_guard.judge_stale），所以这里不需要重写任何判断。

典型用法：
    # 先看会动哪些记录，不写库
    python manage.py close_stale_sessions --dry-run
    # 确认无误后落库
    python manage.py close_stale_sessions
    # 临时收紧阈值（比如刚重启过容器，想立刻把孤儿清掉）
    python manage.py close_stale_sessions --timeout 60
"""
from django.core.management.base import BaseCommand

from dvadmin.bastion.tasks import sweep_stale_sessions_impl


class Command(BaseCommand):
    help = '把空闲超时的 Web SSH 会话（status=active）收成「已结束」'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true',
                            help='只列出将要处理的记录，不写库')
        parser.add_argument('--timeout', type=int, default=None,
                            help='空闲阈值（秒），默认取 settings.BASTION_SSH_IDLE_TIMEOUT')

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        result = sweep_stale_sessions_impl(timeout=options['timeout'], dry_run=dry_run)

        if result.get('skipped'):
            self.stdout.write('空闲超时功能已关闭（BASTION_SSH_IDLE_TIMEOUT=0），本次不做任何处理')
            return

        self.stdout.write(f"阈值 {result['timeout']}s｜粗筛 {result['checked']} 条 active｜"
                          f"命中 {len(result['items'])} 条")
        for item in result['items']:
            self.stdout.write(
                f"  id={item['id']:<6} {item['ip'] or '-':<16} "
                f"{item['start_time']} → {item['end_time']}  "
                f"{item['duration']}s  依据={item['reason']}"
            )
        if dry_run:
            self.stdout.write(self.style.WARNING('--dry-run：以上均未写库'))
        else:
            self.stdout.write(self.style.SUCCESS(f'已收掉 {result["closed"]} 条'))
