#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""龙虾系统（研测运协同平台）—— 菜单与接口权限注册（幂等，可重复执行）

★ 2026-12-01 形态变更：
  从「4 个 iframe 内嵌菜单 + 独立一级目录」改为
  「监控告警 下 1 个跳转菜单」，点击后新标签打开对方系统并自动登录。

做四件事：
  1. 找到「监控告警」目录（没有就创建）
  2. 在其中建/更新子菜单「龙虾系统监控」→ 组件 lobster/jump
  3. 把 2 个后端接口登记成 MenuButton（jump / diagnose）
  4. 给角色授菜单 + 按钮权限（**默认给所有角色**，超管跳过）
  可选：--clean-legacy 删除旧的「龙虾系统」目录及其内嵌子菜单

★ 为什么接口必须登记成 MenuButton（本项目最贵的教训之一）
  漏登记 → 该接口对**非超管**恒返回业务码 4000（HTTP 200 + code 4000），
  前端表现为「页面在、地址拿不到」，日志里看不出是权限问题。
  is_superuser 直通，所以超管测不出来 —— 必须用普通账号验。

用法（在 django 容器里跑）
--------------------------
  docker exec dvadmin3-django python /backend/register_lobster.py --dry-run
  docker exec dvadmin3-django python /backend/register_lobster.py
  docker exec dvadmin3-django python /backend/register_lobster.py --clean-legacy

参数：
  --dry-run          只打印，不写库
  --roles admin,ops  只授权给指定角色（key 或中文名都行）。**不传则授权给所有角色**
  --clean-legacy     删除旧「龙虾系统」目录（含 web_path 以 /lobster 开头的子菜单）
"""
import os
import sys

DRY_RUN = "--dry-run" in sys.argv
CLEAN_LEGACY = "--clean-legacy" in sys.argv

# 挂载到「监控告警」目录下
PARENT_MENU_NAME = "监控告警"
PARENT_FALLBACK = {
    "name": "监控告警",
    "web_path": "/monitor",
    "icon": "ele-Monitor",
    "sort": 4,
}

CHILD_MENU = {
    "name": "龙虾系统监控",
    "web_path": "/monitor/lobster",
    "component": "lobster/jump",       # → web/src/views/lobster/jump.vue
    "component_name": "monitorLobster",
    "icon": "ele-Monitor",
    "sort": 9,                          # 排在监控告警现有子菜单之后
}

LEGACY_PARENT_NAME = "龙虾系统"          # 旧形态的一级目录
LEGACY_PATH_PREFIX = "/lobster"          # 旧形态子菜单的 web_path 前缀

# HTTP method 常量（与 CustomPermission 的 methodList 索引一致）
GET, POST, PUT, DELETE = 0, 1, 2, 3

# ★ api 写成 /api/xxx 形态：permission.py 会同时用「原样」和「/api + 剥前缀后的 path」
#   两种形态去 re.match；写成 /devops/xxx 反而匹配不上。
#   ★★★ 第一列是**菜单中文名**（与 CHILD_MENU["name"] 一致），不是 component_name。
#       写成 component_name 时查不到，脚本只 print(skip) 不报错，
#       上线后接口对非超管恒 4000，前端表现为「页面在、地址拿不到」。
BUTTONS = [
    (CHILD_MENU["name"], "跳转龙虾系统", "lobster:Jump", "/api/lobster/jump/", GET),
    (CHILD_MENU["name"], "环境诊断", "lobster:Diagnose", "/api/lobster/diagnose/", GET),
]

# ★ 默认给**所有角色**授权。
#   2026-12-01 踩过：原来只给了「管理员/运维」，开发角色登录后侧边栏根本没有这个菜单，
#   表现为「菜单没出现」，而不是报错 —— 极难往权限上想。这个页面本来就是全组可看，
#   所以默认全给，需要收窄时用 --roles 显式指定。
SUPER_ROLE_NAMES = ("超级管理员",)


def _parse_roles(argv):
    for i, a in enumerate(argv):
        if a == "--roles" and i + 1 < len(argv):
            return [x.strip() for x in argv[i + 1].split(",") if x.strip()]
        if a.startswith("--roles="):
            return [x.strip() for x in a.split("=", 1)[1].split(",") if x.strip()]
    return []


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
    except Exception as exc:  # noqa: BLE001
        print("[跳过] django 环境不可用：%s" % exc)
        print("       请在 django 容器内执行：docker exec dvadmin3-django python register_lobster.py")
        return False


def main():
    print("=" * 72)
    print("龙虾系统 · 菜单与接口权限注册  %s" % ("[DRY-RUN 只预览]" if DRY_RUN else ""))
    print("=" * 72)

    if not setup_django():
        return

    from django.apps import apps

    Menu = apps.get_model("system", "Menu")
    MenuButton = apps.get_model("system", "MenuButton")
    Role = apps.get_model("system", "Role")
    RoleMenuPermission = apps.get_model("system", "RoleMenuPermission")
    RoleMenuButtonPermission = apps.get_model("system", "RoleMenuButtonPermission")

    # ---- 0. 清理旧形态菜单（可选）
    if CLEAN_LEGACY:
        legacy_parent = Menu.objects.filter(name=LEGACY_PARENT_NAME).first()
        legacy_children = list(Menu.objects.filter(web_path__startswith=LEGACY_PATH_PREFIX))
        if DRY_RUN:
            print("[dry-run] 待删除旧目录「%s」及 %d 个旧子菜单：%s"
                  % (LEGACY_PARENT_NAME, len(legacy_children),
                     [m.web_path for m in legacy_children]))
        else:
            for m in legacy_children:
                m.delete()
            if legacy_parent:
                legacy_parent.delete()
            print("[ok] 已删除旧目录「%s」及 %d 个旧子菜单"
                  % (LEGACY_PARENT_NAME, len(legacy_children)))
    else:
        legacy_count = Menu.objects.filter(web_path__startswith=LEGACY_PATH_PREFIX).count()
        if legacy_count:
            print("[提示] 检测到 %d 个旧形态菜单（web_path 以 %s 开头）。"
                  % (legacy_count, LEGACY_PATH_PREFIX))
            print("       如需清理，加 --clean-legacy 重跑本脚本。")

    # ---- 1. 父目录：监控告警
    parent = Menu.objects.filter(name=PARENT_MENU_NAME, is_catalog=True).first() \
        or Menu.objects.filter(name=PARENT_MENU_NAME).first()
    if parent is None:
        if DRY_RUN:
            print("[dry-run] 待创建目录「%s」" % PARENT_MENU_NAME)
        else:
            parent, _ = Menu.objects.get_or_create(
                name=PARENT_MENU_NAME, is_catalog=True,
                defaults={"web_path": PARENT_FALLBACK["web_path"],
                          "icon": PARENT_FALLBACK["icon"],
                          "sort": PARENT_FALLBACK["sort"],
                          "status": True, "visible": True, "cache": False,
                          "is_link": False, "is_iframe": False})
            print("[ok] 目录「%s」id=%s（新建）" % (parent.name, parent.id))
    if parent is not None:
        print("[ok] 父目录「%s」id=%s" % (parent.name, parent.id))

    # ---- 2. 子菜单
    defaults = {
        "web_path": CHILD_MENU["web_path"],
        "component": CHILD_MENU["component"],
        "component_name": CHILD_MENU["component_name"],
        "icon": CHILD_MENU["icon"],
        "sort": CHILD_MENU["sort"],
        "status": True,
        "cache": False,
        "visible": True,
        "is_catalog": False,
        "is_link": False,
        "is_iframe": False,
    }
    if DRY_RUN:
        existing = Menu.objects.filter(web_path=CHILD_MENU["web_path"]).first()
        print("[dry-run] 菜单「%s」%s" % (
            CHILD_MENU["name"], "已存在 id=%s" % existing.id if existing else "待创建"))
        menu = existing
    else:
        menu, created = Menu.objects.get_or_create(
            name=CHILD_MENU["name"], parent=parent, defaults=defaults)
        if not created:
            for k, v in defaults.items():
                setattr(menu, k, v)
            menu.save()
        print("[ok] 菜单「%s」id=%s %s"
              % (menu.name, menu.id, "（新建）" if created else "（已更新）"))

    # ---- 3. 按钮
    button_map = {}
    for host_name, btn_name, value, api, method in BUTTONS:
        if menu is None:
            print("[skip] 按钮「%s」：菜单未就绪" % btn_name)
            continue
        if DRY_RUN:
            existing = MenuButton.objects.filter(value=value).first()
            print("[dry-run] 按钮「%s」%s" % (btn_name, "已存在" if existing else "待创建"))
            if existing:
                button_map[value] = existing
            continue
        btn, created = MenuButton.objects.get_or_create(
            value=value,
            defaults={"menu": menu, "name": btn_name, "api": api, "method": method})
        if not created:
            btn.menu = menu
            btn.name = btn_name
            btn.api = api
            btn.method = method
            btn.save()
        button_map[value] = btn
        print("[ok] 按钮「%s」value=%s %s"
              % (btn_name, value, "（新建）" if created else "（已更新）"))

    # ---- 4. 角色授权
    wanted = _parse_roles(sys.argv)
    if wanted:
        roles = list(Role.objects.filter(key__in=wanted)) + list(Role.objects.filter(name__in=wanted))
        seen = set()
        roles = [r for r in roles if not (r.id in seen or seen.add(r.id))]
        print("[范围] 仅授权 --roles 指定的角色：%s" % ", ".join(r.name or r.key for r in roles))
    else:
        # 默认全部角色（超管在下面跳过，它天然全通）
        roles = list(Role.objects.all())
        print("[范围] 默认授权给全部 %d 个角色（可用 --roles 收窄）" % len(roles))

    if not roles:
        print("[warn] 没匹配到任何角色，跳过授权。请用 --roles 指定，例如 --roles admin,ops")
        return

    for role in roles:
        if (role.name or "") in SUPER_ROLE_NAMES or (role.key or "") == "superadmin":
            print("[skip] 角色「%s」是超管，天然全通，无需授权" % (role.name or role.key))
            continue
        if menu is not None:
            if DRY_RUN:
                print("[dry-run] 授权 角色「%s」→ 菜单「%s」" % (role.name or role.key, menu.name))
            else:
                RoleMenuPermission.objects.get_or_create(role=role, menu=menu)
        for value, btn in button_map.items():
            if DRY_RUN:
                print("[dry-run] 授权 角色「%s」→ 按钮 %s" % (role.name or role.key, value))
            else:
                RoleMenuButtonPermission.objects.get_or_create(role=role, menu_button=btn)
        if not DRY_RUN:
            print("[ok] 角色「%s」已授 1 个菜单 / %d 个按钮"
                  % (role.name or role.key, len(button_map)))

    print("=" * 72)
    print("下一步：")
    print("  1. 后端：docker compose up -d dvadmin3-django（改过 .env/compose 必须 up -d）")
    print("  2. 前端：改了 web/src 必须重建 web 镜像（docker compose build dvadmin3-web && up -d）")
    print("  3. 用**普通账号**登录，点「监控告警 → 龙虾系统监控」验证")
    print("  4. 若自动弹窗被浏览器拦截，页面上的按钮点一下即可")


if __name__ == "__main__":
    main()
