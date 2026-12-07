# -*- coding: utf-8 -*-
"""
Jenkins 发布管理模型：Jenkins 服务器连接配置 + 角色 Job 可见权限
token 复用堡垒机凭据加密（Fernet，密钥 CREDENTIAL_ENCRYPTION_KEY）
"""
from django.db import models

from dvadmin.bastion.crypto import decrypt, encrypt
from dvadmin.system.models import Role
from dvadmin.utils.models import CoreModel

STATUS_CHOICES = (
    (1, "启用"),
    (0, "停用"),
)


class JenkinsServer(CoreModel):
    """Jenkins 服务器配置：连接地址 + 认证凭据（token 加密存储）"""
    name = models.CharField(max_length=64, verbose_name="服务器名称", help_text="服务器名称")
    url = models.CharField(max_length=255, verbose_name="Jenkins 地址", help_text="如 http://192.168.1.100:8080")
    username = models.CharField(max_length=64, verbose_name="用户名", default="", blank=True,
                                help_text="认证用户名（可为空，用匿名）")
    token = models.TextField(verbose_name="API Token/密码(密文)", null=True, blank=True,
                             help_text="API Token 或密码，加密存储")
    status = models.IntegerField(choices=STATUS_CHOICES, default=1, verbose_name="状态", help_text="状态")
    sort = models.IntegerField(default=1, verbose_name="显示排序", null=True, blank=True, help_text="显示排序")

    class Meta:
        db_table = "jenkins_server"
        verbose_name = "Jenkins 服务器"
        verbose_name_plural = verbose_name
        ordering = ["sort", "-create_datetime"]

    def set_token(self, plain):
        self.token = encrypt(plain) if plain else ''

    def get_token(self):
        return decrypt(self.token)


class JenkinsRolePermission(CoreModel):
    """角色对 Jenkins Job 的可见权限：allowed_paths 前缀列表
    - allowed_paths = []（空）→ 该角色可见全部 Job（管理员/普通运维）
    - allowed_paths = ["dev/", "pre/", "test/"] → 只可见这些路径前缀开头的 Job
    - 某角色没有权限记录 → 无权限（默认拒绝，安全）
    """
    server = models.ForeignKey(to=JenkinsServer, on_delete=models.CASCADE, db_constraint=False,
                               related_name="role_permissions", verbose_name="Jenkins 服务器",
                               help_text="关联的 Jenkins 服务器")
    role = models.ForeignKey(to=Role, on_delete=models.CASCADE, db_constraint=False,
                             verbose_name="角色", help_text="可见性角色")
    allowed_paths = models.JSONField(default=list, blank=True, verbose_name="允许路径前缀",
                                     help_text='JSON 数组，如 ["dev/","pre/","test/"]；空数组=全部')

    class Meta:
        db_table = "jenkins_role_permission"
        verbose_name = "Jenkins 角色权限"
        verbose_name_plural = verbose_name
        ordering = ["id"]

    def __str__(self):
        return f"{self.server.name} / {self.role.name} / {self.allowed_paths}"


# 构建状态
#
# ★ 前两个是**平台自己判的**（Jenkins 还没给出 result）：入队未分配执行器 / 正在构建。
#   后六个是 Jenkins 的 `result` 小写原值，一一对应，不做归并 ——
#   `UNSTABLE`（测试用例有失败但构建通过）与 `FAILURE` 在发布场景下含义不同，
#   合并成一档会让人误以为"构建失败"，实际制品已经产出。
BUILD_STATUS_CHOICES = (
    ("pending", "排队中"),
    ("running", "构建中"),
    ("success", "成功"),
    ("failure", "失败"),
    ("aborted", "已中止"),
    ("unstable", "不稳定"),
    ("not_built", "未构建"),
    ("unknown", "待核对"),
)

# 终态：到达后不再向 Jenkins 查询
BUILD_FINAL_STATUS = ("success", "failure", "aborted", "unstable", "not_built")

# 触发来源
BUILD_SOURCE_CHOICES = (
    ("page", "构建发布页"),
    ("pipeline", "流水线"),
)


class JenkinsBuildRecord(CoreModel):
    """一次构建触发的平台侧台账。

    ★ 为什么必须有这张表
      Jenkins 只认登录凭据。全站共用 `JenkinsServer.username`（通常是 jenkins
      管理员账号），所以 Jenkins 的 Console 永远显示「Started by user jenkins」，
      几百个 Job 也分不出是哪个同事点的。真正点按钮的人**只存在这里**。

    ★ 记录点位必须**两处**，缺一就是残表
      1. `jenkins/views/jenkins.py::build`   → trigger_source='page'
      2. `release/engine.py::_exec_build`    → trigger_source='pipeline'
      两处都调 `build_record.record_build()`；改任一处都要 grep 一遍
      `record_build(` 确认另一处还在（铁律：漏掉的入口恰恰是"没调用"的那些）。

    ★ build_number 不能靠 `lastBuild` 反查
      两个人 30 秒内点同一个 Job 会串号。这里存 `queue_id`（触发响应
      `Location` 头里的队列号），回填时用 `/queue/item/{id}/api/json` 换
      `executable.number` —— 队列号是"我这一次触发"的唯一身份。

    ★ 全部是新建表，不改任何现有表结构：停用菜单即隐身，删表即彻底消失。
    """

    server = models.ForeignKey(to=JenkinsServer, on_delete=models.SET_NULL, null=True, blank=True,
                               db_constraint=False, related_name="build_records",
                               verbose_name="Jenkins 服务器", help_text="关联的 Jenkins 服务器")
    # ★ 服务器名称存快照：服务器被改名或删除后（FK 置 NULL），历史记录仍然可读
    server_name = models.CharField(max_length=64, default="", blank=True,
                                   verbose_name="服务器名称(快照)", help_text="触发时的服务器名称")

    job_full_path = models.CharField(max_length=255, verbose_name="Job 完整路径",
                                     help_text="如 开发环境/中心/backend")
    job_url = models.CharField(max_length=500, default="", blank=True, verbose_name="构建地址",
                               help_text="指到具体 build 的 Jenkins 深链")

    # ---- 对号：把"我这一次触发"和 Jenkins 上的那一次构建精确对上 ----
    queue_id = models.BigIntegerField(null=True, blank=True, verbose_name="队列 ID",
                                      help_text="触发响应 Location 里的 /queue/item/{id}/")
    queue_url = models.CharField(max_length=500, default="", blank=True,
                                 verbose_name="队列地址", help_text="触发响应原样保留")
    build_number = models.IntegerField(null=True, blank=True, verbose_name="构建号",
                                       help_text="回填：queue → executable.number")

    parameters = models.JSONField(default=dict, blank=True, verbose_name="构建参数",
                                  help_text="本次提交的参数（分支 / TAG 等）")

    # ---- 溯源：这就是整张表存在的理由 ----
    trigger_user_name = models.CharField(max_length=64, default="", blank=True,
                                         verbose_name="触发人", help_text="姓名的快照，用户改名或删除后不丢")
    trigger_source = models.CharField(max_length=16, choices=BUILD_SOURCE_CHOICES, default="page",
                                      verbose_name="触发来源", help_text="page=构建发布页 / pipeline=流水线")
    trigger_ip = models.CharField(max_length=64, default="", blank=True, verbose_name="触发 IP")
    pipeline_run_id = models.BigIntegerField(null=True, blank=True, verbose_name="流水线执行 ID",
                                             help_text="来源为流水线时，可跳回那次执行")

    # ---- 结果 ----
    status = models.CharField(max_length=16, choices=BUILD_STATUS_CHOICES, default="pending",
                              verbose_name="状态")
    result_raw = models.CharField(max_length=16, default="", blank=True, verbose_name="Jenkins 原始结果",
                                  help_text="SUCCESS / FAILURE / ABORTED / UNSTABLE / NOT_BUILT")
    duration_ms = models.BigIntegerField(null=True, blank=True, verbose_name="耗时(毫秒)")
    started_at = models.DateTimeField(null=True, blank=True, verbose_name="构建开始时间")
    finished_at = models.DateTimeField(null=True, blank=True, verbose_name="构建结束时间")
    last_sync_at = models.DateTimeField(null=True, blank=True, verbose_name="最后回填时间")

    class Meta:
        db_table = "jenkins_build_record"
        verbose_name = "Jenkins 构建记录"
        verbose_name_plural = verbose_name
        # ★ 必须带 id 做 tie-break：同一秒可写入多条（批量触发），
        #   单独按 create_datetime 排序在"找相邻"时会出现静默跳位。
        ordering = ["-create_datetime", "-id"]
        indexes = [
            # 回填时按 (job, build 号) 定位；也是列表按 Job 筛选的索引
            models.Index(fields=["job_full_path", "build_number"], name="jbr_job_build_idx"),
            # 回填扫描的驱动条件：非终态 + 最近没同步过
            models.Index(fields=["status", "last_sync_at"], name="jbr_status_sync_idx"),
            # 90 天清理
            models.Index(fields=["create_datetime"], name="jbr_create_idx"),
        ]

    def __str__(self):
        return f"{self.job_full_path} #{self.build_number or '?'} / {self.status}"
