#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""版本记录 —— 菜单与按钮权限注册（幂等，可重复执行）

做四件事：
  1. 找到「发布管理」目录（不存在就补建，避免依赖执行顺序）
  2. 在该目录下建子菜单「版本记录」（/releaseVersion）
  3. 把 `release/views/version.py` 上**需要受控**的 @action 登记成 MenuButton
  4. 授权给角色（2026-12-03 定的口径）：
       · 菜单           → 全部角色可见（发布台账对内透明）
       · 增删改查       → 管理员角色 + 运维（key=ops）
       · 仅查询（GET）  → 其余所有角色，只读

     ★ 为什么"只读"要给**所有**剩余角色，而不是只给 key=readonly：
       菜单既然给了全员，按钮就至少要给 GET。否则普通角色点开菜单，
       列表接口恒返回业务码 4000（HTTP 200 + code 4000，看起来像"没登录"），
       用户看到的是报错页而不是空表格 —— 比"看不到菜单"更糟。

★ 为什么每个 CRUD action 都要登记（本项目最贵的教训之一）
----------------------------------------------------------
DVAdmin 的 `CustomPermission` 是拿请求的 (api 路径, HTTP method 下标) 去
`RoleMenuButtonPermission` 里逐条 `re.match(api模板)` 的。所以：

  · 漏登记任何一个 action → 那条接口对**非超管**恒返回业务码 **4000**
    （是 HTTP 200 + code 4000，不是 401/403，看日志很容易误判成"没登录"）
  · 只建 MenuButton、不授 `RoleMenuButtonPermission` → 连超管也是
    「页面在、按钮全没了」（前端按钮显隐拿"当前角色的按钮数据"逐条比对，
    `is_superuser` **不作数**）

★ manifest / service_options **刻意不登记**
-------------------------------------------
这两个 action 在视图里显式写了 `permission_classes=[IsAuthenticated]`，
是为了让部署脚本/外部系统用登录态就能读到台账，不必先具备某个按钮权限。
登记了反而会让人误以为它们受按钮控制 —— 登记表要与真实权限口径一致。

用法（在 django 容器里跑）
--------------------------
  docker cp register_release_version.py dvadmin3-django:/backend/
  docker exec dvadmin3-django python /backend/register_release_version.py --dry-run
  docker exec dvadmin3-django python /backend/register_release_version.py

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

CHILD_MENUS = [
    {
        "name": "版本记录",
        "web_path": "/releaseVersion",
        "component": "release/version/index",
        "component_name": "releaseVersion",
        "icon": "ele-Notebook",
        "sort": 5,
    },
]

# HTTP method 常量（与 CustomPermission 的 methodList 索引一致）
GET, POST, PUT, DELETE = 0, 1, 2, 3

# 按钮定义：(所属菜单 component_name, 按钮名, 权限码, API 路径, method)
# ★ 与 `release/views/version.py` 的 @action 一一对应，改那边记得回来同步
BUTTONS = [
    # ---- 版本主表 ----
    ("releaseVersion", "查询", "versionRecord:Search", "/api/release/version/", GET),
    ("releaseVersion", "新增", "versionRecord:Create", "/api/release/version/", POST),
    ("releaseVersion", "查看", "versionRecord:View", "/api/release/version/{id}/", GET),
    ("releaseVersion", "编辑", "versionRecord:Update", "/api/release/version/{id}/", PUT),
    ("releaseVersion", "删除", "versionRecord:Delete", "/api/release/version/{id}/", DELETE),
    ("releaseVersion", "复制明细", "versionRecord:CopyItems", "/api/release/version/{id}/copy_items/", POST),
    # ---- 版本明细 ----
    ("releaseVersion", "明细查询", "versionRecord:ItemSearch", "/api/release/version_item/", GET),
    ("releaseVersion", "明细新增", "versionRecord:ItemCreate", "/api/release/version_item/", POST),
    ("releaseVersion", "明细编辑", "versionRecord:ItemUpdate", "/api/release/version_item/{id}/", PUT),
    ("releaseVersion", "明细删除", "versionRecord:ItemDelete", "/api/release/version_item/{id}/", DELETE),
]

ADMIN_ROLE_HINTS = ("超级管理员", "管理员", "运维")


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
        print("       请在 django 容器内执行：docker exec dvadmin3-django python register_release_version.py")
        return False


def upsert_menu(Menu, parent, spec):
    defaults = {
        "web_path": spec["web_path"],
        "component": spec["component"],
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
    menu, created = Menu.objects.get_or_create(name=spec["name"], parent=parent, defaults=defaults)
    if not created:
        for k, v in defaults.items():
            setattr(menu, k, v)
        menu.save()
    return menu, created


def main():
    print("=" * 70)
    print("版本记录 · 菜单与按钮注册  %s" % ("[DRY-RUN 只预览]" if DRY_RUN else ""))
    print("=" * 70)

    if not setup_django():
        return

    from django.apps import apps

    Menu = apps.get_model("system", "Menu")
    MenuButton = apps.get_model("system", "MenuButton")
    Role = apps.get_model("system", "Role")
    RoleMenuPermission = apps.get_model("system", "RoleMenuPermission")
    RoleMenuButtonPermission = apps.get_model("system", "RoleMenuButtonPermission")
    Users = apps.get_model("system", "Users")

    # ---- 1. 父目录 ----
    parent = Menu.objects.filter(name=PARENT_MENU["name"], is_catalog=True).first()
    if parent is None:
        parent = Menu.objects.filter(name=PARENT_MENU["name"]).first()
    if parent is None:
        if DRY_RUN:
            print("[dry-run] 父目录「%s」不存在，待创建" % PARENT_MENU["name"])
        else:
            parent, _ = Menu.objects.get_or_create(
                name=PARENT_MENU["name"], is_catalog=True,
                defaults={"web_path": PARENT_MENU["web_path"], "icon": PARENT_MENU["icon"],
                          "sort": PARENT_MENU["sort"], "status": True, "cache": False, "visible": True})
            print("[ok] 父目录「%s」id=%s（新建）" % (parent.name, parent.id))
    if parent is not None:
        print("[ok] 父目录「%s」id=%s" % (parent.name, parent.id))

    # ---- 2. 子菜单 ----
    menu_map = {}
    for spec in CHILD_MENUS:
        if SKIP_MENU:
            menu = Menu.objects.filter(name=spec["name"], parent=parent).first()
            print("[--skip-menu] 使用已有菜单「%s」id=%s" % (spec["name"], menu.id if menu else "未找到"))
        elif DRY_RUN:
            exists = Menu.objects.filter(name=spec["name"], parent=parent).first()
            print("[dry-run] 子菜单「%s」web_path=%s component=%s %s"
                  % (spec["name"], spec["web_path"], spec["component"],
                     "已存在 id=%s" % exists.id if exists else "待创建"))
            menu = exists
        else:
            if parent is None:
                print("[FAIL] 父目录不存在，无法建子菜单")
                return
            menu, created = upsert_menu(Menu, parent, spec)
            print("[ok] 子菜单「%s」id=%s %s" % (menu.name, menu.id, "新建" if created else "已存在(已校正字段)"))
        if menu is not None:
            menu_map[spec["component_name"]] = menu

    if not DRY_RUN:
        print("     ★ 前提：web/src/views/release/version/** 必须已经构建进 web 镜像，")
        print("       否则菜单点进去会因找不到组件而空白（接口没问题，只是页面不在）")

    # ---- 3. 按钮 ----
    btn_by_code = {}
    for comp, bname, value, api, method in BUTTONS:
        menu = menu_map.get(comp)
        if DRY_RUN:
            print("[dry-run] 按钮 %-12s %-28s %s method=%s" % (bname, value, api, method))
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
        print("[dry-run] 授权步骤跳过（--dry-run 不写库）")
        print("[dry-run] 正式执行时的授权口径：")
        print("          菜单         → 全部角色可见")
        print("          增删改查     → 管理员角色 + 运维（key=ops）")
        print("          仅查询(GET)  → 其余所有角色，只读")
        print("=" * 70)
        return

    # ---- 4. 授权 ----
    admin_roles, seen = [], set()
    if hasattr(Role, "admin"):
        for r in Role.objects.filter(admin=True):
            if r.id not in seen:
                seen.add(r.id)
                admin_roles.append(r)
    for r in Role.objects.all():
        if any(h in (r.name or "") for h in ADMIN_ROLE_HINTS) and r.id not in seen:
            seen.add(r.id)
            admin_roles.append(r)
    for u in Users.objects.filter(is_superuser=True):
        for r in u.role.all():
            if r.id not in seen:
                seen.add(r.id)
                admin_roles.append(r)

    ops_role = Role.objects.filter(key="ops").first()
    all_roles = list(Role.objects.all())
    if not all_roles:
        print("[警告] 库里一个角色都没有，菜单/按钮没授出去 → 需要到「角色管理」里手工勾选")
        return

    # ---- 菜单：所有角色可见（发布台账对内透明） ----
    m_cnt = 0
    for menu in menu_map.values():
        for r in all_roles:
            _, c = RoleMenuPermission.objects.get_or_create(role=r, menu=menu)
            m_cnt += 1 if c else 0
    print("[ok] 菜单授权：%d 个角色 × %d 个菜单 → 新增 %d 条"
          % (len(all_roles), len(menu_map), m_cnt))

    # ---- 写权限：只有 管理员 + 运维 ----
    write_roles = list(admin_roles)
    if ops_role and ops_role.id not in seen:
        write_roles.append(ops_role)
    if not write_roles:
        print("[警告] 没识别到管理员/运维角色 → 兜底把写权限授给全部角色（请自行复核）")
        write_roles = list(all_roles)

    write_ids = {r.id for r in write_roles}
    cnt_full = 0
    for r in write_roles:
        for b in btn_by_code.values():
            _, c = RoleMenuButtonPermission.objects.update_or_create(
                role=r, menu_button=b, defaults={"data_range": 3})
            cnt_full += 1 if c else 0
    print("[ok] 读写权限（增删改查）：%s → 新增 %d 条"
          % ("、".join(r.name for r in write_roles), cnt_full))

    # ---- 只读权限：其余**所有**角色，仅 GET ----
    # ★ 口径必须与上面的菜单授权一致：菜单给了全员，按钮就至少要给 GET。
    #   否则普通角色点开菜单 ⇒ 列表接口恒返回业务码 4000（HTTP 200 + code 4000，
    #   看起来像"没登录"）⇒ 用户看到的是一个报错页，而不是空表格。
    #   这条是 2026-12-03 发现并修的：原脚本只给 key=readonly 的角色授只读，
    #   其余角色"有菜单、无按钮" —— 等于把每个普通用户都引到一个 4000 页面。
    read_roles = [r for r in all_roles if r.id not in write_ids]

    # ★★ 降权必须"显式删"，不能只靠"不新增"：
    #    `update_or_create` 只会补上缺的授权，**永远不会收回已有的**。
    #    若该角色此前被授过写权限（旧版脚本跑过、或页面上手工勾过），
    #    旧的 PUT/DELETE 会一直留在库里 ⇒ 页面按钮虽不显示，
    #    但手工构造请求照样能改 —— "只读"变成纸面承诺。
    revoked = 0
    for r in read_roles:
        stale = (RoleMenuButtonPermission.objects
                 .filter(role=r, menu_button__in=list(btn_by_code.values()))
                 .exclude(menu_button__method=GET))
        revoked += stale.count()
        stale.delete()
    if revoked:
        print("[ok] 收回越权：删除只读角色身上 %d 条非 GET 授权" % revoked)

    cnt_ro = 0
    for r in read_roles:
        for b in btn_by_code.values():
            if b.method != GET:
                continue                       # 只给查询/查看，不给增删改
            _, c = RoleMenuButtonPermission.objects.update_or_create(
                role=r, menu_button=b, defaults={"data_range": 3})
            cnt_ro += 1 if c else 0
    if read_roles:
        print("[ok] 只读权限（仅 GET）：%s → 新增 %d 条"
              % ("、".join(r.name for r in read_roles), cnt_ro))
    else:
        print("[提示] 没有「仅只读」的角色，全员已具备写权限")

    # ---- 5. 回显 ----
    print()
    print("--- 按钮清单 ---")
    for comp, menu in menu_map.items():
        for b in MenuButton.objects.filter(menu=menu):
            roles = RoleMenuButtonPermission.objects.filter(menu_button=b).count()
            print("  %-16s id=%-5s %-12s %-28s method=%s 已授权角色=%d"
                  % (comp, b.id, b.name, b.value, b.method, roles))

    print()
    print("=" * 70)
    print("完成。接下来必须做：")
    print("  1) docker exec dvadmin3-django python manage.py migrate release")
    print("     （新增 release_version / release_version_item 两张表）")
    print("  2) docker restart dvadmin3-django")
    print("     （urls.py / views 变更需要重启才加载）")
    print("  3) 重建 web 镜像（.vue 是编译进镜像的，新增页面必须重建）")
    print("  4) 重新登录（菜单/按钮权限在重新登录后才生效）")
    print("  5) 验证：GET /api/release/version/ 应返回空列表而不是 404")
    print("=" * 70)


if __name__ == "__main__":
    main()
