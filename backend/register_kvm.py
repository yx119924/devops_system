#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""KVM 管理系统 —— 菜单与接口权限注册（幂等，可重复执行）

做四件事：
  1. 找到「资产管理」目录（没有就报错退出）
  2. 在「资产管理」下建 / 更新子菜单「KVM管理」→ 组件 kvm/jump
  3. 把 2 个后端接口登记成 MenuButton（jump / diagnose）
  4. 角色授权：**复制「服务器管理」的可见角色**（谁看得到服务器管理，谁看得到 KVM管理），
     并给这些角色授 2 个按钮权限（不做全量授权，fail closed）

★ 为什么按钮必须同时授 RoleMenuButtonPermission
  漏授 → 接口对非超管恒返回业务码 4000（HTTP 200），前端表现为「页面在、地址拿不到」；
  is_superuser 直通，超管测不出来 —— 必须用普通账号验。

★ 为什么角色按「服务器管理」复制而不是全量放开
  KVM 只有一个 admin 账号，能点开菜单的人就是 KVM 的管理员 ——
  权限边界完全由菜单可见性决定，所以默认不向新角色开放。

★ 第一列是**菜单中文名**（与 CHILD["name"] 一致），不是 component_name。
  写错时查不到按钮宿主，脚本只 skip 不报错，上线后非超管恒 4000。

用法（在 django 容器里跑）
--------------------------
  docker exec dvadmin3-django python /backend/register_kvm.py --dry-run
  docker exec dvadmin3-django python /backend/register_kvm.py

参数：
  --dry-run            只打印，不写库
  --roles admin,ops    不复制「服务器管理」，改为只授给指定角色（key 或中文名都行）
  --sort N             指定排序（默认排在「文件传输」之后）
"""

import os
import sys

DRY_RUN = "--dry-run" in sys.argv

PARENT_NAME = "资产管理"

CHILD = {
    "name": "KVM管理",
    "web_path": "/kvm",
    "component": "kvm/jump",          # → web/src/views/kvm/jump.vue
    "component_name": "kvmJump",
    "icon": "ele-Monitor",
}

# 角色可见性的参照菜单：能看「服务器管理」的角色才拿得到「KVM管理」
REFERENCE_MENU = "服务器管理"
# 排序参照：排到「文件传输」之后（没有就排最后）
SORT_REFERENCE = "文件传输"

# HTTP method 常量（与 CustomPermission 的 methodList 索引一致）
GET, POST, PUT, DELETE = 0, 1, 2, 3

# ★ api 写成 /api/kvm/xxx 形态：permission.py 会同时用「原样」和「/api + 剥前缀后的 path」
#   两种形态去 re.match；写成 /devops/xxx 反而匹配不上。
BUTTONS = [
    (CHILD["name"], "跳转KVM系统", "kvm:Jump", "/api/kvm/jump/", GET),
    (CHILD["name"], "环境诊断", "kvm:Diagnose", "/api/kvm/diagnose/", GET),
]


def _parse_roles(argv):
    for i, a in enumerate(argv):
        if a == "--roles" and i + 1 < len(argv):
            return [x.strip() for x in argv[i + 1].split(",") if x.strip()]
        if a.startswith("--roles="):
            return [x.strip() for x in a.split("=", 1)[1].split(",") if x.strip()]
    return []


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
    except Exception as exc:  # noqa: BLE001
        print("[跳过] django 环境不可用：%s" % exc)
        print("       请在 django 容器内执行：docker exec dvadmin3-django python register_kvm.py")
        return False


def main():
    print("=" * 72)
    print("KVM管理 · 菜单与接口权限注册  %s" % ("[DRY-RUN 只预览]" if DRY_RUN else ""))
    print("=" * 72)

    if not setup_django():
        return

    from django.apps import apps

    Menu = apps.get_model("system", "Menu")
    MenuButton = apps.get_model("system", "MenuButton")
    Role = apps.get_model("system", "Role")
    RoleMenuPermission = apps.get_model("system", "RoleMenuPermission")
    RoleMenuButtonPermission = apps.get_model("system", "RoleMenuButtonPermission")

    # ---- 1. 父目录：资产管理
    parent = Menu.objects.filter(name=PARENT_NAME, is_catalog=True).first() \
        or Menu.objects.filter(name=PARENT_NAME).first()
    if parent is None:
        print("[FAIL] 找不到父目录「%s」，请确认基础数据已初始化" % PARENT_NAME)
        return
    print("[ok] 父目录「%s」id=%s  web_path=%s" % (parent.name, parent.id, parent.web_path))

    # ---- 2. 子菜单
    existing = Menu.objects.filter(name=CHILD["name"], parent=parent).first()
    sort = _sort_arg()
    if sort is None:
        ref_sort = Menu.objects.filter(name=SORT_REFERENCE, parent=parent).first()
        if ref_sort is not None:
            sort = ref_sort.sort + 1
        else:
            sort = (Menu.objects.filter(parent=parent).count() + 1)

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
        print("[dry-run] 菜单「%s」%s  sort=%s"
              % (CHILD["name"], "已存在 id=%s（将更新）" % existing.id if existing else "待创建", sort))
        menu = existing
    else:
        if existing:
            for k, v in defaults.items():
                setattr(existing, k, v)
            existing.save()
            menu = existing
            print("[ok] 菜单「%s」已存在 id=%s，已按最新配置更新" % (menu.name, menu.id))
        else:
            menu = Menu.objects.create(name=CHILD["name"], parent=parent, **defaults)
            print("[ok] 菜单「%s」已创建 id=%s  web_path=%s  component=%s"
                  % (menu.name, menu.id, menu.web_path, menu.component))

    # ---- 3. 按钮
    button_map = {}
    for host_name, btn_name, value, api, method in BUTTONS:
        if host_name != CHILD["name"]:
            print("[warn] 按钮「%s」的宿主写成 %r，应为 %r —— 跳过"
                  % (btn_name, host_name, CHILD["name"]))
            continue
        if menu is None:
            print("[skip] 按钮「%s」：菜单未就绪" % btn_name)
            continue
        if DRY_RUN:
            existing_btn = MenuButton.objects.filter(value=value).first()
            print("[dry-run] 按钮「%s」%s" % (btn_name, "已存在" if existing_btn else "待创建"))
            if existing_btn:
                button_map[value] = existing_btn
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
        scope = "仅 --roles 指定（%s）" % ", ".join(r.name or r.key for r in roles)
        print("[范围] %s" % scope)
    else:
        # 复制「服务器管理」的可见角色（fail closed）
        ref = Menu.objects.filter(name=REFERENCE_MENU, parent=parent).first()
        if ref is None:
            print("[warn] 找不到参照菜单「%s」，跳过角色授权（可用 --roles 显式指定）" % REFERENCE_MENU)
            return
        role_ids = list(RoleMenuPermission.objects.filter(menu=ref).values_list("role_id", flat=True))
        roles = list(Role.objects.filter(id__in=role_ids))
        print("[范围] 复制「%s」的可见角色：%d 个 %s"
              % (REFERENCE_MENU, len(roles), [r.name or r.key for r in roles]))

    for role in roles:
        if DRY_RUN:
            print("[dry-run] 授权 角色「%s」→ 菜单「%s」+ %d 个按钮"
                  % (role.name or role.key, CHILD["name"], len(BUTTONS)))
            continue
        if menu is None:
            continue
        RoleMenuPermission.objects.get_or_create(role=role, menu=menu)
        for value, btn in button_map.items():
            RoleMenuButtonPermission.objects.get_or_create(role=role, menu_button=btn)
        print("[ok] 角色「%s」已授 1 个菜单 / %d 个按钮" % (role.name or role.key, len(button_map)))

    print("=" * 72)
    print("下一步（缺一不可）：")
    print("  1. 服务器 ~/aichem/xwops/.env 的 KVM 配置块里填 admin 登录密码（真值只写 .env，不入库）")
    print("  2. docker compose up -d dvadmin3-django   （改了 .env 必须 up -d，restart 不重读）")
    print("  3. docker compose build dvadmin3-web && docker compose up -d dvadmin3-web")
    print("     （改了前端 + 新增 8082 端口 + 挂载 kvm-login.html，必须重建并重建容器）")
    print("  4. docker exec dvadmin3-web nginx -t  # 先在容器里验证配置语法")
    print("  5. 防火墙放行 8082；浏览器访问 http://<服务器>:8082 应能打开 KVM 登录页")
    print("  6. 用普通账号点「资产管理 → KVM管理」，应自动打开新标签并已登录为 admin")


if __name__ == "__main__":
    main()
