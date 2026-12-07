from rest_framework import routers

from dvadmin.jenkins.views.build_record import JenkinsBuildRecordViewSet
from dvadmin.jenkins.views.jenkins import JenkinsRoleGrantViewSet, JenkinsServerViewSet

router = routers.SimpleRouter()
router.register(r'server', JenkinsServerViewSet, basename='jenkins_server')
# 构建记录（台账）：只读 + sync 回填。写入只发生在触发构建的那一刻。
router.register(r'build_record', JenkinsBuildRecordViewSet, basename='jenkins_build_record')
# 「角色管理」页里的 Jenkins 目录授权面板（角色视角：一个角色 × 所有服务器）
router.register(r'role_grant', JenkinsRoleGrantViewSet, basename='jenkins_role_grant')

urlpatterns = router.urls
