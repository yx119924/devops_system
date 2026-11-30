#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""龙虾系统（研测运协同平台）—— 菜单与接口权限注册（幂等，可重复执行）

做四件事：
  1. 确保一级目录「龙虾系统」存在（is_catalog=True，web_path=/lobster）
  2. 在其中建 4 个内嵌菜单，组件统一指向 lobster/embed
  3. 把 2 个后端接口登记成 MenuButton（sso-token / diagnose）
  4. 给指定角色授菜单 + 按钮权限

★ 为什么接口必须登记成 MenuButton（本项目最贵的教训之一）
  漏登记 → 该接口对**非超管**恒返回业务码 4000（HTTP 200 + code 4000），
  前端表现为「页面在、地址拿不到」，日志里看不出是权限问题。
  is_superuser 直通，所以超管测不出来 —— 必须用普通账号验。

★ sso-token 是 4 个菜单共用的接口，只挂在「龙虾环境统计」下；
  但权限判断是按 URL 全局匹配的，所以**凡是给了任一龙虾菜单的角色，
  都要同时授这个按钮**，脚本已按此处理。

用法（在 django 容器里跑）
--------------------------
  docker cp register_lobster.py dvadmin3-django:/backend/
  docker exec dvadmin3-django python /backend/register_lobster.py --dry-run
  docker exec dvadmin3-django python /backend/register_lobster.py

参数：
  --dry-run          只打印，不写库
  --roles admin,ops  指定拿权限的角色（key 或中文名都行），不传则用下方默认
"""
import os
import sys

DRY_RUN = "--dry-run" in sys.argv

PARENT_MENU = {
    "name": "龙虾系统",
    "web_path": "/lobster",
    "icon": "ele-Monitor",
    "sort": 9,
}

CHILD_MENUS = [
    {"name": "龙虾环境统计", "web_path": "/lobster/env-stat", "component_name": "lobsterEnvStat",
     "icon": "ele-PieChart", "sort": 1},
    {"name": "灵境造物登录统计", "web_path": "/lobster/lingjing", "component_name": "lobsterLingjing",
     "icon": "ele-DataLine", "sort": 2},
    {"name": "服务状态监控", "web_path": "/lobster/service", "component_name": "lobsterService",
     "icon": "ele-Odometer", "sort": 3},
    {"name": "全景监控", "web_path": "/lobster/panorama", "component_name": "lobsterPanorama",
     "icon": "ele-VideoCamera", "sort": 4},
]

# ★ 7 个页面共用同一个组件。dynamicImport 用 startsWith 匹配，
#   组件名写成 lobster/embed 只会命中 views/lobster/embed.vue。
EMBED_COMPONENT = "lobster/embed"

# HTTP method 常量（与 CustomPermission 的 methodList 索引一致）
GET, POST, PUT, DELETE = 0, 1, 2, 3

# ★ api 写成 /api/xxx 形态：permission.py 会同时用「原样」和「/api + 剥前缀后的 path」
#   两种形态去 re.match；写成 /devops/xxx 反而匹配不上。
#   ★★★ 第一列是**菜单中文名**（CHILD_MENUS 里的 name），不是 component_name。
#       写成 component_name 时 menu_map.get() 返回 None，脚本只 print(skip) 不报错，
#       上线后接口对非超管恒 4000，前端表现为「页面在、地址拿不到」。
#       test_wiring.py 有专门断言守这一条。
BUTTONS = [
    ("龙虾环境统计", "取免密地址", "lobster:SsoToken", "/api/lobster/sso-token/", GET),
    ("龙虾环境统计", "环境诊断", "lobster:Diagnose", "/api/lobster/diagnose/", GET),
]

DEFAULT_ROLE_HINTS = ("超级管理员", "管理员", "运维")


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

    # ---- 1. 父目录
    parent = Menu.objects.filter(name=PARENT_MENU["name"], is_catalog=True).first()
    if parent is None:
        if DRY_RUN:
            print("[dry-run] 待创建目录「%s」" % PARENT_MENU["name"])
            parent = None
        else:
            parent, _ = Menu.objects.get_or_create(
                name=PARENT_MENU["name"], is_catalog=True,
                defaults={"web_path": PARENT_MENU["web_path"], "icon": PARENT_MENU["icon"],
                          "sort": PARENT_MENU["sort"], "status": True, "visible": True,
                          "cache": False, "is_link": False, "is_iframe": False})
            print("[ok] 目录「%s」id=%s（新建）" % (parent.name, parent.id))
    if parent is not None:
        print("[ok] 目录「%s」id=%s" % (parent.name, parent.id))

    # ---- 2. 子菜单
    menu_map = {}
    for spec in CHILD_MENUS:
        defaults = {
            "web_path": spec["web_path"],
            "component": EMBED_COMPONENT,
            "component_name": spec["component_name"],
            "icon": spec["icon"],
            "sort": spec["sort"],
            "status": True,
            "cache": False,
            "visible": True,
            "is_catalog": False,
            "is_link": False,
            "is_iframe": False,
        }
        if DRY_RUN:
            existing = Menu.objects.filter(web_path=spec["web_path"]).first()
            print("[dry-run] 菜单「%s」%s" % (
                spec["name"], "已存在 id=%s" % existing.id if existing else "待创建"))
            if existing:
                menu_map[spec["name"]] = existing
            continue

        menu, created = Menu.objects.get_or_create(
            name=spec["name"], parent=parent, defaults=defaults)
        if not created:
            for k, v in defaults.items():
                setattr(menu, k, v)
            menu.save()
        menu_map[spec["name"]] = menu
        print("[ok] 菜单「%s」id=%s %s" % (menu.name, menu.id, "（新建）" if created else "（已更新）"))

    # ---- 3. 按钮
    button_map = {}
    for menu_name, btn_name, value, api, method in BUTTONS:
        menu = menu_map.get(menu_name)
        if menu is None:
            print("[skip] 按钮「%s」：找不到宿主菜单「%s」" % (btn_name, menu_name))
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
        print("[ok] 按钮「%s」value=%s %s" % (btn_name, value, "（新建）" if created else "（已更新）"))

    # ---- 4. 角色授权
    wanted = _parse_roles(sys.argv)
    if wanted:
        roles = list(Role.objects.filter(key__in=wanted)) + list(Role.objects.filter(name__in=wanted))
        seen, roles = set(), [r for r in roles if not (r.id in seen or seen.add(r.id))]
    else:
        roles = list(Role.objects.filter(name__in=DEFAULT_ROLE_HINTS)) + \
                list(Role.objects.filter(key__in=("admin", "ops")))

    if not roles:
        print("[warn] 没匹配到任何角色，跳过授权。请用 --roles 指定，例如 --roles admin,ops")
        return

    for role in roles:
        if role.name in ("超级管理员",) or role.key == "superadmin":
            print("[skip] 角色「%s」是超管，天然全通，无需授权" % (role.name or role.key))
            continue
        for menu in menu_map.values():
            if menu is None:
                continue
            if DRY_RUN:
                print("[dry-run] 授权 角色「%s」→ 菜单「%s」" % (role.name or role.key, menu.name))
                continue
            RoleMenuPermission.objects.get_or_create(role=role, menu=menu)
        for value, btn in button_map.items():
            if DRY_RUN:
                print("[dry-run] 授权 角色「%s」→ 按钮 %s" % (role.name or role.key, value))
                continue
            RoleMenuButtonPermission.objects.get_or_create(role=role, menu_button=btn)
        if not DRY_RUN:
            print("[ok] 角色「%s」已授 %d 个菜单 / %d 个按钮"
                  % (role.name or role.key, len(menu_map), len(button_map)))

    print("=" * 72)
    print("下一步：")
    print("  1. 后端：docker compose restart dvadmin3-django")
    print("  2. 前端：改了 web/src 必须重建 web 镜像（docker compose build dvadmin3-web && up -d）")
    print("  3. 用**普通账号**（非超管）登录，点开「龙虾系统 → 龙虾日志」验证")
    print("  4. 把 web/src/views/lobster/config.ts 里 7 条 target 换成真实 hash 路径")


if __name__ == "__main__":
    main()
