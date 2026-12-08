# -*- coding: utf-8 -*-
from django.urls import path
from rest_framework import routers

from dvadmin.bastion.views import sftp
from dvadmin.bastion.views.command_log import CommandLogViewSet
from dvadmin.bastion.views.credential import CredentialViewSet
from dvadmin.bastion.views.dispatch import CommandDispatchViewSet
from dvadmin.bastion.views.session import SessionRecordViewSet

router = routers.SimpleRouter()
router.register(r'credential', CredentialViewSet, basename='bastion_credential')
router.register(r'session', SessionRecordViewSet, basename='bastion_session')
router.register(r'command_log', CommandLogViewSet, basename='bastion_command_log')
router.register(r'dispatch', CommandDispatchViewSet, basename='bastion_command_dispatch')

# 文件传输：RPC 风格的固定路径（不套 ViewSet —— 这些动作用不上 list/create 那套路由，
# 也不想要 CustomPermission 的 MenuButton 反查，权限在视图内部逐次判定）。
urlpatterns = router.urls + [
    path('sftp/servers/', sftp.ServerOptionsView.as_view(), name='bastion_sftp_servers'),
    path('sftp/list/', sftp.ListDirView.as_view(), name='bastion_sftp_list'),
    path('sftp/download/', sftp.DownloadView.as_view(), name='bastion_sftp_download'),
    path('sftp/upload/', sftp.UploadView.as_view(), name='bastion_sftp_upload'),
    # 分片上传（大文件 + 断点续传）：init 建任务 → chunk 追加 → status 查进度 → finish 推送
    path('sftp/upload/init/', sftp.UploadInitView.as_view(), name='bastion_sftp_upload_init'),
    path('sftp/upload/chunk/', sftp.UploadChunkView.as_view(), name='bastion_sftp_upload_chunk'),
    path('sftp/upload/status/', sftp.UploadStatusView.as_view(), name='bastion_sftp_upload_status'),
    path('sftp/upload/finish/', sftp.UploadFinishView.as_view(), name='bastion_sftp_upload_finish'),
    path('sftp/mkdir/', sftp.MkdirView.as_view(), name='bastion_sftp_mkdir'),
    path('sftp/rename/', sftp.RenameView.as_view(), name='bastion_sftp_rename'),
    path('sftp/delete/', sftp.DeleteView.as_view(), name='bastion_sftp_delete'),
]
