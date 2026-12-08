#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""文件传输 —— 菜单注册（幂等，可重复执行）

做两件事：
  1. 在「资产管理」目录下建子菜单「文件传输」（/transfer → cmdb/transfer/index）
  2. 把「服务器管理」已有的角色可见性**复制**给新菜单
     —— 能看服务器列表的角色，才可能用到文件传输；没授权的角色不自动获得

★ 为什么不登记 MenuButton
  本模块的接口（``/bastion/sftp/*``）全部用 ``IsAuthenticated`` + 视图内
  ``require_access`` 判定，不走 ``CustomPermission``（它按 URL+method 反查
  MenuButton，查不到就一律 4000）。所以这里只需要菜单本身。
  权限的真正边界是「资产授权 + 凭据档位」，与 Web SSH 完全一致。

用法（在 django 容器里跑）
--------------------------
  docker cp register_transfer.py dvadmin3-django:/backend/
  docker exec dvadmin3-django python /backend/register_transfer.py --dry-run   # 先看
  docker exec dvadmin3-django python /backend/register_transfer.py             # 再写

参数：
  --dry-run        只打印，不写库
  --no-role-copy   只建菜单，不复制角色可见性（之后在「角色管理」里手工勾）
  --sort N         指定排序（默认排在「服务器管理」之后）
"""

import os
import sys

DRY_RUN = "--dry-run" in sys.argv
NO_ROLE_COPY = "--no-role-copy" in sys.argv

PARENT_NAME = "资产管理"
CHILD = {
    "name": "文件传输",
    "web_path": "/transfer",
    "component": "cmdb/transfer/index",
    "component_name": "cmdbTransfer",
    "icon": "ele-UploadFilled",
}
# 用来"参照"可见性的菜单：谁能看服务器管理，谁就能看文件传输
REFERENCE_MENU = "服务器管理"


def _sort_arg():
    for i, a in enumerate(sys.argv):
        if a == "--sort" and i + 1 < len(sys.argv):
            return int(sys.argv[i + 1])
        if a.startswith("--sort="):
            return int(a.split("=", 1)[1])
    return None


def setup_django():
    for p in (os.environ.get("XWOPS_BACKEND"), "/backend", "/opt/devops-platform/backend"):
        if p and os.path.isfile(os.path.join(p, "application", "settings.py")):
            if p not in sys.path:
                sys.path.insert(0, p)
            break
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "application.settings")
    try:
        import django
        django.setup()
        return True
    except Exception as exc:                                       # noqa: BLE001
        print("[跳过] django 环境不可用：%s" % exc)
        print("       请在 django 容器内执行：docker exec dvadmin3-django python register_transfer.py")
        return False


def main():
    print("=" * 72)
    print("文件传输 · 菜单注册  %s" % ("[DRY-RUN 只预览]" if DRY_RUN else ""))
    print("=" * 72)

    if not setup_django():
        return

    from django.apps import apps

    Menu = apps.get_model("system", "Menu")
    RoleMenuPermission = apps.get_model("system", "RoleMenuPermission")

    parent = Menu.objects.filter(name=PARENT_NAME, is_catalog=True).first() \
        or Menu.objects.filter(name=PARENT_NAME).first()
    if parent is None:
        print("[FAIL] 找不到父目录「%s」，请确认基础数据已初始化" % PARENT_NAME)
        return
    print("[ok] 父目录「%s」id=%s  web_path=%s" % (parent.name, parent.id, parent.web_path))

    existing = Menu.objects.filter(name=CHILD["name"], parent=parent).first()
    sort = _sort_arg()
    if sort is None:
        # 插到「服务器管理」之后；找不到参照就排到最后
        ref = Menu.objects.filter(name=REFERENCE_MENU, parent=parent).first()
        sort = (ref.sort + 1) if ref else (Menu.objects.filter(parent=parent).count() + 1)

    defaults = {
        "web_path": CHILD["web_path"],
        "component": CHILD["component"],
        "component_name": CHILD["component_name"],
        "icon": CHILD["icon"],
        "sort": sort,
        "status": True,
        "cache": False,
        "visible": True,
        "is_catalog": False,
        "is_link": False,
        "is_iframe": False,
    }

    if DRY_RUN:
        print("[dry-run] 子菜单「%s」%s  sort=%s"
              % (CHILD["name"], "已存在 id=%s（将更新）" % existing.id if existing else "待创建", sort))
        menu = existing
    else:
        if existing:
            for k, v in defaults.items():
                setattr(existing, k, v)
            existing.save()
            menu = existing
            print("[ok] 子菜单「%s」已存在 id=%s，已按最新配置更新" % (menu.name, menu.id))
        else:
            menu = Menu.objects.create(name=CHILD["name"], parent=parent, **defaults)
            print("[ok] 子菜单「%s」已创建 id=%s  web_path=%s  component=%s"
                  % (menu.name, menu.id, menu.web_path, menu.component))

    if NO_ROLE_COPY:
        print("[skip] --no-role-copy：不复制角色可见性，请到「角色管理 → 菜单权限」手工勾选")
        return

    ref = Menu.objects.filter(name=REFERENCE_MENU, parent=parent).first()
    if ref is None:
        print("[warn] 找不到参照菜单「%s」，跳过角色复制" % REFERENCE_MENU)
        return

    # ★ 只复制"已经有服务器管理"的角色，不做全量授权 ——
    #   新功能默认不给任何角色开门，避免越权（fail closed）。
    role_ids = list(RoleMenuPermission.objects.filter(menu=ref).values_list("role_id", flat=True))
    if not role_ids:
        print("[warn] 「%s」尚未授予任何角色，跳过复制" % REFERENCE_MENU)
        return

    if DRY_RUN:
        print("[dry-run] 将把菜单可见性复制给 %d 个角色：%s" % (len(role_ids), role_ids))
        return

    if menu is None:
        print("[FAIL] 菜单未创建，无法复制角色可见性")
        return

    added = 0
    for rid in role_ids:
        _, created = RoleMenuPermission.objects.get_or_create(role_id=rid, menu=menu)
        if created:
            added += 1
    print("[ok] 角色可见性：参照「%s」的 %d 个角色，新赠 %d 条" % (REFERENCE_MENU, len(role_ids), added))
    print("     如需收回，到「系统管理 → 角色管理 → 菜单权限」取消勾选即可")
    print("=" * 72)
    print("完成。前端生效条件：重建 web 镜像（前端编译进镜像），然后硬刷浏览器。")


if __name__ == "__main__":
    main()
