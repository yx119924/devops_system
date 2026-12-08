# -*- coding: utf-8 -*-
"""构建记录（Jenkins 台账）ViewSet —— **只读** + 一个回填动作。

端点清单（★ 每个 @action 都要在 `register_jenkins_build_record.py` 里逐条登记
MenuButton，漏一条那个接口对非超管恒返回业务码 4000）：

===============================================================  ============================
``GET  /api/jenkins/build_record/``                                列表（筛选 / 搜索 / 分页）
``GET  /api/jenkins/build_record/{id}/``                           单条详情
``POST /api/jenkins/build_record/sync/``                           回填非终态记录的结果
===============================================================  ============================

★ 为什么没有 create / update / delete
  台账只能由「触发构建」这一个动作产生。手工增删改等于把审计记录变成可编辑的
  记事本 —— 那就失去了"溯源"的意义。三个方法显式返回错误，比"靠权限拦住"
  更难被误解：接口层就不存在这个能力。
"""
from rest_framework import serializers
from rest_framework.decorators import action

from dvadmin.jenkins.build_record import sees_all_records, sync_records
from dvadmin.jenkins.models import JenkinsBuildRecord
from dvadmin.utils.json_response import DetailResponse, ErrorResponse
from dvadmin.utils.serializers import CustomModelSerializer
from dvadmin.utils.viewset import CustomModelViewSet


class JenkinsBuildRecordSerializer(CustomModelSerializer):
    """台账序列化器。字段全量下发 —— 详情抽屉里要展示 parameters 原文。"""

    class Meta:
        model = JenkinsBuildRecord
        fields = '__all__'
        read_only_fields = ['id']


class JenkinsBuildRecordViewSet(CustomModelViewSet):
    """构建记录。只读体检 + 结果回填。"""

    queryset = JenkinsBuildRecord.objects.select_related('server').all()
    serializer_class = JenkinsBuildRecordSerializer
    # 模糊搜索：Job 路径 / 触发人 / 服务器名
    # ★ 这三个**只放 search_fields、绝不能同时放 filter_fields**：
    #   `CustomDjangoFilterBackend` 会先按 filter_fields 做一次精确匹配，
    #   `SearchLikeBackend` 再做 icontains，两者 AND ⇒ 搜"backend"查不到
    #   "开发环境/中心/backend"。同理 frontend 的搜索框以**列 key** 平铺进 query。
    search_fields = ['job_full_path', 'trigger_user_name', 'server_name']
    # 精确筛选：枚举 + 外键
    filter_fields = ['status', 'trigger_source', 'server', 'pipeline_run_id']
    # 台账是全团队共享的审计数据，不按部门切分。
    # ★ 用这个开关，**不要**写 `extra_filter_class = []`：那会把 SearchLikeBackend
    #   一起清掉，所有搜索框静默返回全量（2026-11-09 踩过，13 个 ViewSet 中招）。
    disable_dept_scope = True

    def get_queryset(self):
        """数据可见范围：**超管 / 运维看全部，其他人只看自己触发的**。

        ★ 为什么在 `creator` 上过滤而不是用 DVAdmin 的「仅本人」数据级权限：
          那套是 `filter(creator=user, dept_belong_id=user_dept_id)`，而台账写入时
          没有设置 `dept_belong_id`（只写 `creator`）⇒ 用了会所有人都查不到。
          判据见 `build_record.sees_all_records()`。

        ★ 列表过滤只是第一层；`sync` 动作也必须同样收窄，
          否则普通账号能通过轮询推进**别人**记录的状态（见下面的 sync）。
        """
        qs = super().get_queryset()
        user = getattr(self.request, 'user', None)
        if sees_all_records(user):
            return qs
        if user is None or not getattr(user, 'pk', None):
            return qs.none()
        return qs.filter(creator=user)

    @action(methods=['POST'], detail=False, url_path='sync')
    def sync(self, request, *args, **kwargs):
        """回填非终态记录。前端列表页打开 / 30 秒轮询时调用。

        可选 body：``{"ids": [1,2,3]}`` —— 只刷指定记录（详情抽屉的「刷新本条」）。
        不传则按「最近 10 分钟优先 + 更早欠账补齐」的顺序刷，单次最多 30 条、
        预算 8 秒（全站只有 4 个 uvicorn worker，不能让它占住一个槽）。

        ★ 权限收窄：普通账号只刷**自己的**记录。否则一个只能看自己记录的人，
          仍能通过这个接口推进别人的记录状态（虽然读不到内容，但写副作用不该有）。
        """
        ids = None
        if isinstance(request.data, dict):
            raw = request.data.get('ids')
            if isinstance(raw, (list, tuple)):
                ids = [int(x) for x in raw if str(x).isdigit()][:30]

        user = getattr(request, 'user', None)
        only_creator = None if sees_all_records(user) else user
        try:
            stats = sync_records(ids=ids, only_creator=only_creator)
        except Exception as exc:                                   # noqa: BLE001
            return ErrorResponse(msg='回填失败：%s' % exc)

        msg = '已检查 %d 条，更新 %d 条' % (stats.get('checked', 0), stats.get('updated', 0))
        if stats.get('truncated'):
            msg += '（本轮预算用尽，剩余 %d 条下次继续）' % stats.get('remaining', 0)
        return DetailResponse(data=stats, msg=msg)

    # ------------------------------------------------------------------
    # 显式禁写：见文件头「为什么没有 create / update / delete」
    # ------------------------------------------------------------------
    def create(self, request, *args, **kwargs):
        return ErrorResponse(msg='构建记录由系统在触发构建时自动写入，不支持手工新增')

    def update(self, request, *args, **kwargs):
        return ErrorResponse(msg='构建记录是审计数据，不支持修改')

    def destroy(self, request, *args, **kwargs):
        return ErrorResponse(msg='构建记录是审计数据，不支持删除')
