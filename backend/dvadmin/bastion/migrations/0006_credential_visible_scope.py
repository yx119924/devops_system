# -*- coding: utf-8 -*-
"""凭据加「可见范围」（三档）并回填三条存量凭据。

背景
----
线上现象：任何角色进 Web SSH 的凭据下拉都能看到 `manager`(root) 与
`日志采集-root`(私钥)。根因是 `bastion/access.py` 对"通用凭据"（`server` 为空）
无条件放行 —— 跟用户是谁无关。档位字段就是给这类凭据补的闸。

为什么默认值必须是 all
----------------------
存量凭据若一上线就默认"仅管理员可见"，命令下发 / Web SSH 的凭据下拉会瞬间空掉，
用户看到的是"功能坏了"而不是"权限收紧了"。所以字段默认 all（**零行为变化**），
高危凭据靠本迁移的**显式回填**收敛。

回填口径（2026-12-03 用户确认）
------------------------------
============================  ==========  ==========================================
凭据名称                       回填档位     理由
============================  ==========  ==========================================
业务账号-aichem                all         开发要能登测试机，业务账号本就是低权
日志采集-root                  ops         运维自建采集任务要用（用户明确：给运维可见）
manager                       admin       全域 root，只该超管选
============================  ==========  ==========================================

★ 按名称**精确匹配**，不做模糊匹配 —— 宁可漏改让人在 migrate 输出里看见告警后手工补，
  也不要因为 `contains` 命中一条无关凭据、悄悄收掉别人的可用权限。
"""
import sys

from django.db import migrations, models

BACKFILL = {
    '业务账号-aichem': 'all',
    '日志采集-root': 'ops',
    'manager': 'admin',
}


def _say(msg):
    """容器 locale 不确定，中文直接 print 在 POSIX 下可能 UnicodeEncodeError。"""
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:                                          # noqa: BLE001
        pass
    print(msg)


def backfill_scope(apps, schema_editor):
    Credential = apps.get_model('bastion', 'Credential')
    total = Credential.objects.count()
    for name, scope in BACKFILL.items():
        n = Credential.objects.filter(name=name).update(visible_scope=scope)
        if n:
            _say('    [credential] %s → %s（%d 条）' % (name, scope, n))
        else:
            _say('    [credential] ⚠ 未找到「%s」，该条保持默认 all —— 请到凭据管理页手工确认'
                 % name)

    # ★ 兜底自检：即使名字对不上，也要让人看见"还剩多少条 root 对全员开放"。
    #   这条不自动改任何数据 —— 只是把漏网之鱼变成 migrate 输出里的一行告警。
    risky = Credential.objects.filter(visible_scope='all', username='root').count()
    if risky:
        _say('    [credential] ⚠ 仍有 %d 条 username=root 的凭据对所有登录用户可见，请复核' % risky)
    _say('    [credential] 共 %d 条凭据，回填规则 %d 条' % (total, len(BACKFILL)))


def rollback_scope(apps, schema_editor):
    """回滚数据时把档位统一退回 all（字段本身由 AddField 的反向操作删除）。"""
    Credential = apps.get_model('bastion', 'Credential')
    Credential.objects.update(visible_scope='all')


class Migration(migrations.Migration):

    dependencies = [
        ('bastion', '0005_alter_commandlog_source'),
    ]

    operations = [
        migrations.AddField(
            model_name='credential',
            name='visible_scope',
            field=models.CharField(
                choices=[('all', '全员可用'), ('ops', '运维/管理员'), ('admin', '仅管理员')],
                db_index=True, default='all',
                help_text='谁能在凭据列表与选择下拉里看到它：全员 / 运维+管理员 / 仅管理员',
                max_length=16, verbose_name='可见范围'),
        ),
        migrations.RunPython(backfill_scope, rollback_scope),
    ]
