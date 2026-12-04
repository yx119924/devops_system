# -*- coding: utf-8 -*-
"""凭据可见范围（三档）—— 纯逻辑，**不 import 任何 Django/DRF**。

为什么要单独拆一个模块
----------------------
``bastion/access.py`` 顶部 import 了 DRF 的 ``PermissionDenied``，``models.py`` import 了
Django，两者在离线机上都加载不起来。而"某个人该看到哪几条凭据"恰恰是最该在**上线前**
就跑断言的部分 —— 一旦算错，开发会直接在下拉里看到 root 账号。
所以把判定抽到这里：零依赖，``.work/verify_cred_scope/`` 可 `importlib` 直接加载真身。

三档语义
--------
=============  =============================================  ==============================
档位            谁能在「凭据列表 / 选择下拉」里看到              典型用途
=============  =============================================  ==============================
``all``        所有登录用户                                   业务账号（开发要登测试机）
``ops``        超管 + 资产运营者（持有 server CUD 按钮权限）     运维级账号
``admin``      仅超管                                        全域 root / 高危账号
=============  =============================================  ==============================

层递关系：``admin`` ⊂ ``ops`` ⊂ ``all``。判定只看**身份**，不看部门 ——
DVAdmin 的 ``dept_belong_id`` 是创建人部门的单值审计戳，表达不了"一条凭据同时给两个角色看"
（同 ``cmdb/models.py::ServerGrant`` 里的取舍说明）。

为什么 ``ops`` 复用 ``is_asset_admin`` 而不另立一套"运维角色"判定
------------------------------------------------------------------
两套口径一旦分开，就会出现"看得到这台机器、却选不到能登它的凭据"的裂缝 ——
而这类裂缝只会被用户当成 bug 去补，最后两套判定悄悄跑偏。
"""
# 档位常量（值会落库，改动等于数据迁移，别随手改名）
SCOPE_ALL = 'all'
SCOPE_OPS = 'ops'
SCOPE_ADMIN = 'admin'

# 供 Credential.visible_scope 的 choices 使用
SCOPE_CHOICES = (
    (SCOPE_ALL, '全员可用'),
    (SCOPE_OPS, '运维/管理员'),
    (SCOPE_ADMIN, '仅管理员'),
)

# ★ 默认值只能是 all：存量凭据若一上线就"仅管理员可见"，
#   命令下发 / Web SSH 的凭据下拉会瞬间空掉，功能看起来像坏了。
#   高危凭据靠迁移里的显式回填补齐，不靠默认值兜。
DEFAULT_SCOPE = SCOPE_ALL


def allowed_scopes(is_admin, is_ops):
    """当前身份**能看到的档位集合**，供 queryset ``visible_scope__in=`` 直接用。

    :param is_admin: 是否超管（``user.is_superuser``）
    :param is_ops:   是否资产运营者（``bastion.access.is_asset_admin``）
    :returns: 档位元组，恒不为空 —— ``all`` 对所有登录用户开放

    入参用布尔而不是 user 对象，是为了让本模块在无 Django 的离线环境也能被断言。
    """
    if is_admin:
        return (SCOPE_ALL, SCOPE_OPS, SCOPE_ADMIN)
    if is_ops:
        return (SCOPE_ALL, SCOPE_OPS)
    return (SCOPE_ALL,)


def scope_allows(scope, is_admin, is_ops):
    """单条凭据是否对该身份可见。

    未知档位（脏数据 / 未来新增档位但旧代码）→ ``False``。
    这里刻意 fail closed：宁可让人"看不到一条该看的凭据"来投诉，
    也不要"看到一条不该看的 root 凭据"而无人发现。
    """
    return scope in allowed_scopes(is_admin, is_ops)
