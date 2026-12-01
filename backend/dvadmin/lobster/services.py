# -*- coding: utf-8 -*-
"""龙虾系统（研测运协同平台）对接 —— 纯逻辑层

设计约束（改动前请先读）：

1. **本模块不在顶层 import django / requests**，只做字符串与结构处理。
   这样 ``.work/verify_lobster/test_backend.py`` 才能脱离 Django 离线跑。
2. **密钥绝不落日志**：对外只暴露 ``mask_secret()`` 的结果，
   任何 logger 调用都不得带原始 secretBase64。
3. **对方接口 HTTP 恒 200**（见《外部登录接口文档》第 2 页），
   成败只能看响应体的 ``code``。因此 ``parse_login_response`` 以 code 为准，
   不能因为 HTTP 200 就当成功。
4. 免密模式下 token 会出现在 iframe 的 URL 里，调用方必须保证
   「对方页面用完立即 history.replaceState 清掉」，否则会留在浏览器历史里。
"""

from urllib.parse import urlencode

# 外部免密登录接口路径
EXTERNAL_LOGIN_PATH = "/api/base/externalLogin"

# 登录完成后落到对方哪个页面（hash 路由，可在 .env 用 LOBSTER_TARGET_PATH 覆盖）
DEFAULT_TARGET_PATH = "/layout/dashboard"

# token 缓存安全余量：不足 10 分钟就重新取，避免把「马上过期」的 token 发出去
TOKEN_SAFETY_SECONDS = 600


def normalize_base_url(raw):
    """规整对方系统地址：补 http:// 前缀、去尾部斜杠。

    ★ 地址**不在代码里写死**，唯一来源是 `.env` 的 `LOBSTER_BASE_URL`
      （经 conf/env.py 读进 settings）。
      空值一律返回空串，由调用方给出明确提示 —— 刻意不回落硬编码默认值，
      否则「改了 .env 却没生效」时会静默连到旧地址，比直接报错更难查。
    """
    s = (raw or "").strip()
    if not s:
        return ""
    if not s.lower().startswith(("http://", "https://")):
        s = "http://" + s
    return s.rstrip("/")


def build_login_payload(username, secret_base64):
    """构造 externalLogin 请求体。

    空用户名或空密钥一律本地抛 ValueError —— 绝不能把空密钥发给对方，
    那既浪费一次请求，也会把「配置没填」伪装成「凭证无效」，排障时误导人。
    """
    u = (username or "").strip()
    secret = (secret_base64 or "").strip()
    if not u:
        raise ValueError("username 不能为空")
    if not secret:
        raise ValueError("secretBase64 未配置")
    return {"username": u, "secretBase64": secret}


def parse_login_response(body, http_status=200):
    """解析 externalLogin 响应。

    返回 ``(ok, token, expires_at_ms, msg)``。

    ★ code=0 但 data 里没有 token，一律判失败：
      否则前端会拿空 token 去拼 URL，表现为「iframe 白屏 + 无任何报错」。
    """
    if http_status != 200:
        return False, "", 0, "对方返回 HTTP %s" % http_status
    if not isinstance(body, dict):
        return False, "", 0, "对方返回的不是 JSON 对象"

    code = body.get("code")
    if code != 0:
        msg = body.get("msg") or ("外部登录失败（code=%s）" % code)
        return False, "", 0, str(msg)

    data = body.get("data") or {}
    if not isinstance(data, dict):
        return False, "", 0, "响应 data 结构异常"

    token = str(data.get("token") or "").strip()
    if not token:
        return False, "", 0, "响应里没有 token"

    try:
        expires_at = int(data.get("expiresAt") or 0)
    except (TypeError, ValueError):
        expires_at = 0

    return True, token, expires_at, "ok"


def build_frame_url(base_url, target_path="", token=None):
    """拼 iframe 地址（保留：免密模式仍可能用到）。

    两种模式：

    - **无 token（默认）**：直连目标页 ``base/#/layout/xxx``。
      未登录时 GVA 自己的路由守卫会弹登录页，登录完由它跳回；
      已登录则直达 —— 所以不必显式打开 ``#/login``。
    - **有 token（免密）**：走 ``#/external-login?token=..&redirect=..``，
      前提是对方前端已支持从 query 读 token（否则会停在表单页）。
    """
    base = normalize_base_url(base_url)
    path = (target_path or "").strip()
    if path and not path.startswith("/"):
        path = "/" + path

    if token:
        q = urlencode({"token": token})
        if path:
            q = q + "&" + urlencode({"redirect": path})
        return "%s/#/external-login?%s" % (base, q)

    return "%s/#%s" % (base, path) if path else "%s/#" % base


def build_portal_url(portal_base, token, target_path=""):
    """拼「本机同源中转页」的地址（推荐形态，2026-12-01）。

    形如：``http://192.168.0.163:8081/lobster-login#token=<JWT>&to=%2Flayout%2Fdashboard``

    ★ token 放在 **hash** 里，而不是 query：
      hash 不会随请求发给服务器，因此不会出现在 nginx 访问日志里；
      页面用 history.replaceState 立即清掉，也不会留在浏览器历史。
    ★ 中转页与 nginx 反代的对方站点同源（同一个 8081），
      所以它能直接写对方要读的那个 localStorage —— 全程不需要对方改代码。
    """
    base = normalize_base_url(portal_base)
    path = (target_path or DEFAULT_TARGET_PATH).strip()
    if path and not path.startswith("/"):
        path = "/" + path

    params = {"token": token}
    if path:
        params["to"] = path
    return "%s/lobster-login#%s" % (base, urlencode(params))


def build_jump_url(base_url, username, secret=None, target_path="",
                   login_page="", redirect=""):
    """拼「跳转到对方系统并自动登录」的完整地址。

    支持两种对方实现（由 login_page 是否为空决定），两者都需要对方前端配合：

    **A. 入口拦截模式（login_page 为空，推荐）**
        {base}/?username=..&secretBase64=..#/layout/dashboard
        ★ 注意参数在 `#` **之前** —— 这样对方在 App 启动时读 `location.search`
          就能拿到；若放在 `#` 之后就是 hash 里的 query，`location.search` 读不到。
        对方改造点：App 启动入口判断 `location.search` 有无 username/secret，
        有则换取 token 写本地存储，然后正常渲染首页。

    **B. 跳板页模式（login_page 形如 /external-login.html）**
        {base}{login_page}?username=..&secretBase64=..&redirect=/layout/dashboard
        对方改造点：在这个页面里静默完成登录，然后 location.replace(redirect)。

    ★★★ 安全提示：本函数会把 `secretBase64` 放进 URL（2026-12-01 过渡决定），
        它会出现在地址栏与浏览器历史里。正式方案应改为「后端签发一次性 token」，
        届时只改本函数，调用方无需改动。
    """
    base = normalize_base_url(base_url)
    path = (target_path or DEFAULT_TARGET_PATH).strip()
    if path and not path.startswith("/"):
        path = "/" + path

    params = {"username": (username or "").strip()}
    if secret:
        params["secretBase64"] = secret

    page = (login_page or "").strip()
    if page:
        # 跳板页模式：参数放页面路径后，目标放 redirect
        if not page.startswith("/"):
            page = "/" + page
        if path:
            params["redirect"] = path
        return "%s%s?%s" % (base, page, urlencode(params))

    # 入口拦截模式：参数在 # 之前，目标作为 hash 路由
    q = urlencode(params)
    return "%s/?%s#%s" % (base, q, path) if path else "%s/?%s" % (base, q)


def cache_ttl_seconds(expires_at_ms, now_ms=None, safety=TOKEN_SAFETY_SECONDS):
    """token 缓存时长 = 剩余有效期 - 安全余量；算不出来或已过期一律返回 0。"""
    if not expires_at_ms:
        return 0
    if now_ms is None:
        import time

        now_ms = int(time.time() * 1000)
    remain = int(expires_at_ms) - int(now_ms)
    ttl = remain // 1000 - safety
    return ttl if ttl > 0 else 0


def resolve_remote_username(local_username, mapping=None):
    """XwOps 登录名 → 对方系统 username。

    默认同名直通；``mapping`` 里配了才替换（用于两边命名不一致的个例）。
    """
    u = (local_username or "").strip()
    if not u:
        return ""
    if isinstance(mapping, dict):
        mapped = str(mapping.get(u) or "").strip()
        if mapped:
            return mapped
    return u


def mask_secret(secret, keep=4):
    """日志/报错里展示密钥时用：只露首尾各 4 位，中间全星号。"""
    s = secret or ""
    if not s:
        return ""
    if len(s) <= keep * 2:
        return "*" * len(s)
    return s[:keep] + "*" * (len(s) - keep * 2) + s[-keep:]
