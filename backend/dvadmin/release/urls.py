from rest_framework import routers

from dvadmin.release.views.pipeline import (
    PipelineNodeToolViewSet,
    PipelineRunViewSet,
    PipelineViewSet,
)
from dvadmin.release.views.version import (
    ReleaseVersionItemViewSet,
    ReleaseVersionViewSet,
)

router = routers.SimpleRouter()
# 发布流水线（「发布管理 → 流水线编排 / 执行记录」）
# ★ 前端调用路径形如 /api/release/pipeline/；nginx 的 `rewrite ^/api/(.*)$ /$1 break`
#   会削掉最外层 /api，落到这里的 api/release/ 前缀上。
router.register(r'pipeline', PipelineViewSet, basename='release_pipeline')
router.register(r'run', PipelineRunViewSet, basename='release_run')
# 节点工具（预检）。只有一个 detail=False 的 POST 动作 ⇒ SimpleRouter 会跳过
# 空映射的 list/retrieve 路由，只留 `/api/release/node/preview/`。
router.register(r'node', PipelineNodeToolViewSet, basename='release_node')

# 版本记录（「发布管理 → 版本记录」）
# ★ 与上面的流水线**完全独立**：不读 Pipeline、不写 Pipeline，两者不产生任何关联。
# ★ `version` 与 `version_item` 两个前缀不会互相遮蔽（DRF 按注册顺序生成，
#   且 `manifest/`、`service_options/` 属于 version 的 list 级 action，
#   会排在 `version/{pk}/` 之前）。
router.register(r'version', ReleaseVersionViewSet, basename='release_version')
router.register(r'version_item', ReleaseVersionItemViewSet, basename='release_version_item')

urlpatterns = router.urls
