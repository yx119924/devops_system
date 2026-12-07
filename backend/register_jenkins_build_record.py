#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""构建记录 —— 菜单与按钮权限注册（幂等，可重复执行）

做四件事：
  1. 找到「发布管理」目录（不存在就补建）
  2. 在该目录下建子菜单「构建记录」，**排在「构建发布」之后**（截图里红框那个位置）
  3. 登记 3 个 MenuButton：查询 / 查看 / 刷新结果
  4. 授权：菜单 + 全部按钮 → **所有角色**

★ 为什么按钮全部给所有角色（含那个 POST 的「刷新结果」）
  本模块是**只读台账**：三个按钮没有一个是"改业务数据"的。
  · 查询 / 查看 → GET
  · 刷新结果   → POST，但只更新 `build_record` 自己的 status / build_number /
                 last_sync_at，不触碰任何业务表，也不触发构建
  如果不给全员：普通账号点开菜单，列表接口或 30 秒轮询恒返回业务码 4000
  （HTTP 200 + code 4000，看起来像"没登录"），用户看到的是报错页而不是空表格 ——
  比"看不到菜单"更糟。这个坑 2026-12-03 在「版本记录」上踩过一次。

★ 排序：必须唯一（铁律 #36）
  「构建发布」现在是 sort=2，若直接给新菜单 sort=3，会和「流水线编排」撞号 ——
  撞号后菜单上下移会「找相邻」静默跳位。所以新建时把 sort >= 目标位的
  全体 +1，腾出唯一的空位。**已存在时只校正自身字段，不再挪别人**，
  否则每跑一次脚本，后面所有菜单就整体后移一格。

用法（在 django 容器里跑）
--------------------------
  docker cp register_jenkins_build_record.py dvadmin3-django:/backend/
  docker exec dvadmin3-django python /backend/register_jenkins_build_record.py --dry-run
  docker exec dvadmin3-django python /backend/register_jenkins_build_record.py

参数：
  --dry-run   只打印，不写库
  --skip-menu 只注册按钮/授权，不动菜单
"""
import os
import sys

DRY_RUN = "--dry-run" in sys.argv
SKIP_MENU = "--skip-menu" in sys.argv

PARENT_MENU = {
    "name": "发布管理",
    "web_path": "/publish",
    "icon": "ele-Promotion",
    "sort": 5,
}

# 排在哪个兄弟菜单之后（找不到就落在最后）
AFTER_SIBLING = "构建发布"

CHILD_MENU = {
    "name": "构建记录",
    "web_path": "/jenkins-build",
    "component": "jenkins/build/index",
    "component_name": "jenkinsBuildRecord",
    "icon": "ele-DocumentCopy",
    "fallback_sort": 6,
}

# HTTP method 常量（与 CustomPermission 的 methodList 索引一致）
GET, POST, PUT, DELETE = 0, 1, 2, 3

# 按钮定义：(所属菜单 component_name, 按钮名, 权限码, API 路径, method)
# ★ 与 `jenkins/views/build_record.py` 的端点清单一一对应，改那边记得回来同步
BUTTONS = [
    ("jenkinsBuildRecord", "查询", "buildRecord:Search", "/api/jenkins/build_record/", GET),
    ("jenkinsBuildRecord", "查看", "buildRecord:View", "/api/jenkins/build_record/{id}/", GET),
    ("jenkinsBuildRecord", "刷新结果", "buildRecord:Sync", "/api/jenkins/build_record/sync/", POST),
]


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
        print("       请在 django 容器内执行：docker exec dvadmin3-django python register_jenkins_build_record.py")
        return False


def _report_duplicate_sort(Menu, parent):
    """只报告、不擅自修：重复的 sort 很可能是人工排出来的，改了会打乱别的菜单。"""
    from django.db.models import Count
    dup = (Menu.objects.filter(parent=parent)
           .values('sort').annotate(n=Count('id')).filter(n__gt=1).order_by('sort'))
    rows = list(dup)
    if rows:
        print("[警告] 「%s」下存在 sort 重复（铁律 #36：重复会导致上下移跳位）：" % parent.name)
        for r in rows:
            names = list(Menu.objects.filter(parent=parent, sort=r['sort']).values_list('name', flat=True))
            print("        sort=%s → %s" % (r['sort'], '、'.join(names)))
        print("        本次不擅自改；请到「菜单管理」手工调整后再跑本脚本。")


def ensure_menu(Menu, parent, spec):
    """建菜单（幂等）。返回 (menu, created)。

    ★ 新建时才挪别人；已存在时只校正自身 —— 否则重跑会把整排菜单往后顶。
    """
    existing = Menu.objects.filter(name=spec["name"], parent=parent).first()
    if existing is not None:
        changed = []
        for k in ("web_path", "component", "component_name", "icon"):
            if getattr(existing, k, None) != spec[k]:
                setattr(existing, k, spec[k])
                changed.append(k)
        if changed:
            existing.save()
        print("[ok] 菜单「%s」id=%s 已存在（校正字段：%s）"
              % (existing.name, existing.id, '、'.join(changed) or '无'))
        return existing, False

    anchor = Menu.objects.filter(name=AFTER_SIBLING, parent=parent).first()
    if anchor is not None:
        target_sort = int(anchor.sort or 0) + 1
        # 腾位：把 sort >= 目标位的全部 +1；用 update 一条 SQL，避免逐条 save
        from django.db.models import F
        moved = (Menu.objects.filter(parent=parent, sort__gte=target_sort)
                 .update(sort=F('sort') + 1))
        if moved:
            print("[ok] 为插入腾位：sort>=%s 的 %d 个菜单各 +1" % (target_sort, moved))
    else:
        target_sort = spec["fallback_sort"]
        print("[提示] 没找到兄弟菜单「%s」，新菜单落在 sort=%s" % (AFTER_SIBLING, target_sort))

    menu = Menu.objects.create(
        name=spec["name"], parent=parent, sort=target_sort,
        web_path=spec["web_path"], component=spec["component"],
        component_name=spec["component_name"], icon=spec["icon"],
        status=True, cache=False, visible=True,
        is_catalog=False, is_link=False, is_iframe=False,
    )
    print("[ok] 菜单「%s」id=%s（新建，sort=%s）" % (menu.name, menu.id, target_sort))
    return menu, True


def main():
    print("=" * 70)
    print("构建记录 · 菜单与按钮注册  %s" % ("[DRY-RUN 只预览]" if DRY_RUN else ""))
    print("=" * 70)

    if not setup_django():
        return

    from django.apps import apps

    Menu = apps.get_model("system", "Menu")
    MenuButton = apps.get_model("system", "MenuButton")
    Role = apps.get_model("system", "Role")
    RoleMenuPermission = apps.get_model("system", "RoleMenuPermission")
    RoleMenuButtonPermission = apps.get_model("system", "RoleMenuButtonPermission")

    # ---- 1. 父目录 ----
    parent = Menu.objects.filter(name=PARENT_MENU["name"], is_catalog=True).first()
    if parent is None:
        parent = Menu.objects.filter(name=PARENT_MENU["name"]).first()
    if parent is None:
        if DRY_RUN:
            print("[dry-run] 父目录「%s」不存在，正式执行时会补建" % PARENT_MENU["name"])
            return
        parent, _ = Menu.objects.get_or_create(
            name=PARENT_MENU["name"], is_catalog=True,
            defaults={"web_path": PARENT_MENU["web_path"], "icon": PARENT_MENU["icon"],
                      "sort": PARENT_MENU["sort"], "status": True, "cache": False, "visible": True})
        print("[ok] 父目录「%s」id=%s（新建）" % (parent.name, parent.id))
    else:
        print("[ok] 父目录「%s」id=%s" % (parent.name, parent.id))

    _report_duplicate_sort(Menu, parent)

    # ---- 2. 子菜单 ----
    menu = None
    if SKIP_MENU:
        menu = Menu.objects.filter(name=CHILD_MENU["name"], parent=parent).first()
        print("[--skip-menu] 使用已有菜单「%s」id=%s"
              % (CHILD_MENU["name"], menu.id if menu else "未找到"))
    elif DRY_RUN:
        exists = Menu.objects.filter(name=CHILD_MENU["name"], parent=parent).first()
        print("[dry-run] 子菜单「%s」web_path=%s component=%s %s"
              % (CHILD_MENU["name"], CHILD_MENU["web_path"], CHILD_MENU["component"],
                 "已存在 id=%s" % exists.id if exists else "待创建"))
        menu = exists
    else:
        menu, _created = ensure_menu(Menu, parent, CHILD_MENU)
        print("     ★ 前提：web/src/views/jenkins/build/** 必须已经构建进 web 镜像，")
        print("       否则菜单点进去会因找不到组件而空白（接口没问题，只是页面不在）")

    # ---- 3. 按钮 ----
    btn_by_code = {}
    for comp, bname, value, api, method in BUTTONS:
        if DRY_RUN:
            print("[dry-run] 按钮 %-8s %-24s %-42s method=%s" % (bname, value, api, method))
            continue
        if menu is None:
            print("[skip] 按钮 %s：菜单 %s 不存在" % (value, comp))
            continue
        obj, created = MenuButton.objects.update_or_create(
            menu=menu, value=value, defaults={"name": bname, "api": api, "method": method})
        btn_by_code[value] = obj
        print("[ok] 按钮 %s（%s）" % (value, "新建" if created else "更新"))

    if DRY_RUN:
        print()
        print("[dry-run] 授权步骤跳过。正式执行口径：菜单 + 3 个按钮 → 全部角色")
        print("=" * 70)
        return

    # ---- 4. 授权（菜单 + 全部按钮 → 所有角色）----
    all_roles = list(Role.objects.all())
    if not all_roles:
        print("[警告] 库里一个角色都没有 → 需要到「角色管理」里手工勾选")
        return

    if menu is not None:
        cnt = 0
        for r in all_roles:
            _, c = RoleMenuPermission.objects.get_or_create(role=r, menu=menu)
            cnt += 1 if c else 0
        print("[ok] 菜单授权：%d 个角色 → 新增 %d 条" % (len(all_roles), cnt))

    cnt_b = 0
    for r in all_roles:
        for b in btn_by_code.values():
            _, c = RoleMenuButtonPermission.objects.update_or_create(
                role=r, menu_button=b, defaults={"data_range": 3})
            cnt_b += 1 if c else 0
    print("[ok] 按钮授权：%d 个角色 × %d 个按钮 → 新增 %d 条"
          % (len(all_roles), len(btn_by_code), cnt_b))

    # ---- 5. 回显 ----
    print()
    print("--- 按钮清单 ---")
    if menu is not None:
        for b in MenuButton.objects.filter(menu=menu).order_by('id'):
            roles = RoleMenuButtonPermission.objects.filter(menu_button=b).count()
            print("  id=%-5s %-10s %-24s %-42s method=%s 已授权角色=%d"
                  % (b.id, b.name, b.value, b.api, b.method, roles))

    print()
    print("=" * 70)
    print("完成。接下来必须做：")
    print("  1) docker exec dvadmin3-django python manage.py migrate jenkins")
    print("     （只新建 jenkins_build_record 一张表，不动任何现有表）")
    print("  2) docker restart dvadmin3-django")
    print("     （urls.py / views 变更需要重启才加载）")
    print("  3) 重建 web 镜像（jenkins/build/** 是编译进镜像的）")
    print("  4) 重新登录（菜单/按钮权限在重新登录后才生效）")
    print("  5) 验证：普通账号打开「构建记录」应是空表格，不是报错页")
    print("=" * 70)


if __name__ == "__main__":
    main()
