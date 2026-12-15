# -*- coding: utf-8 -*-
"""KVM 管理系统（KVM Manager）对接 —— 纯逻辑层

设计约束（改动前请先读）：

1. **本模块不在顶层 import django / requests**，只做字符串与结构处理，
   这样 ``.work/verify_kvm/test_backend.py`` 才能脱离 Django 离线跑。
2. **KVM 只有一个 admin 账号**（账号密码由 .env 的 KVM_USERNAME / KVM_PASSWORD 注入）：
   单点登录的本质是「XwOps 后端替所有拿到菜单权限的登录用户，用 admin 向 KVM 换 token」，
   所以**菜单可见范围就是权限边界**（register_kvm.py 按「服务器管理」的角色复制，默认不放开）。
3. **密码 / token 绝不落日志**：对外只暴露 ``mask_secret()``；token 只在 URL 的 hash
   片段里传递（hash 不随请求发给服务器，不进 nginx 访问日志），中转页用完立即跳转替换历史。
4. 对方登录接口失败返回 HTTP 401 + ``{"detail": "用户名或密码错误"}``；
   HTTP 200 且响应体有非空 ``access_token`` 才算成功。
"""

import base64
import json
from urllib.parse import urlencode

# 对方登录接口（FastAPI：POST /api/auth/login  {username, password} -> {access_token, ...}）
LOGIN_PATH = "/api/auth/login"

# 登录完成后落到对方哪个页面（hash 路由）。KVM 前端登录成功跳 "/"，即 /#/。
DEFAULT_TARGET_PATH = "/"

# token 缓存安全余量：不足 10 分钟就重新取，避免把「马上过期」的 token 发出去
TOKEN_SAFETY_SECONDS = 600

# token 不是 JWT（解析不出 exp）时的默认缓存时长（秒）
DEFAULT_TOKEN_TTL = 1800


def normalize_base_url(raw):
    """规整对方系统地址：补 http:// 前缀、去尾部斜杠；空值返回空串。

    ★ 地址**不在代码里写死**，唯一来源是 `.env` 的 `KVM_BASE_URL`
      （经 conf/env.py 读进 settings）。空值返回空串由调用方给出明确提示 ——
      刻意不回落硬编码默认值，否则「改了 .env 却没生效」时会静默连到旧地址。
    """
    s = (raw or "").strip()
    if not s:
        return ""
    if not s.lower().startswith(("http://", "https://")):
        s = "http://" + s
    return s.rstrip("/")


def build_login_payload(username, password):
    """构造 /api/auth/login 请求体。

    空用户名或空密码一律本地抛 ValueError —— 绝不能把空密码发给对方，
    那既浪费一次请求，也会把「配置没填」伪装成「密码错误」，排障时误导人。
    """
    u = (username or "").strip()
    p = password or ""
    if not u:
        raise ValueError("username 不能为空")
    if not p:
        raise ValueError("KVM_PASSWORD 未配置")
    return {"username": u, "password": p}


def parse_login_response(body, http_status=200):
    """解析登录响应，返回 ``(ok, token, msg)``。

    - HTTP 200 且 body 里 ``access_token`` 非空 → 成功
    - 其他状态码：优先取 body 的 ``detail`` 当错误文案（FastAPI 默认格式）
    - HTTP 200 但没有 access_token → 判失败：不能拿空 token 去拼 URL，
      否则前端表现为「白屏 / 弹回登录页」而没有任何报错
    """
    detail = ""
    if isinstance(body, dict):
        detail = str(body.get("detail") or body.get("msg") or "").strip()

    if http_status != 200:
        if detail:
            # 同时带上状态码：401 是密码错、500 是对方挂了，排障时要分得开
            return False, "", "%s（HTTP %s）" % (detail, http_status)
        return False, "", "KVM 系统返回 HTTP %s" % http_status
    if not isinstance(body, dict):
        return False, "", "KVM 系统返回的不是 JSON 对象"

    token = str(body.get("access_token") or "").strip()
    if not token:
        return False, "", detail or "响应里没有 access_token"

    return True, token, "ok"


def build_portal_url(portal_base, token, target_path=""):
    """拼「本机同源中转页」的地址。

    形如：``http://192.168.0.163:8082/kvm-login#token=<JWT>&to=%2F``

    ★ token 放在 **hash** 里而不是 query：
      hash 不会随请求发给服务器，因此不会出现在 nginx 访问日志里；
      中转页用 location.replace 立即替换，也不会留在浏览器历史。
    ★ 中转页与 nginx 8082 反代的 KVM 站点同源（同协议+主机+端口），
      所以它能直接写对方要读的 ``localStorage['kvm_token']`` —— 全程不需要 KVM 改代码。
    """
    base = normalize_base_url(portal_base)
    path = (target_path or DEFAULT_TARGET_PATH).strip()
    if path and not path.startswith("/"):
        path = "/" + path

    params = {"token": token}
    if path:
        params["to"] = path
    return "%s/kvm-login#%s" % (base, urlencode(params))


def mask_secret(secret, keep=2):
    """诊断接口展示密码时用：只露首尾各 keep 位，中间全星号。"""
    s = secret or ""
    if not s:
        return ""
    if len(s) <= keep * 2:
        return "*" * len(s)
    return s[:keep] + "*" * (len(s) - keep * 2) + s[-keep:]


def _jwt_payload(token):
    """尽力解析 JWT 的 payload（不验签，只用来算过期时间）；失败返回 None。"""
    try:
        parts = (token or "").split(".")
        if len(parts) != 3:
            return None
        seg = parts[1]
        seg += "=" * (-len(seg) % 4)
        raw = base64.urlsafe_b64decode(seg.encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        return None


def token_cache_ttl(token, now_ms=None, default=DEFAULT_TOKEN_TTL,
                    safety=TOKEN_SAFETY_SECONDS):
    """算出这个 token 应该缓存多久（秒）。

    - token 是 JWT 且有数字 ``exp`` → ``exp - 现在 - 安全余量``；算出来 <= 0 返回 0（不缓存）
    - token 不是 JWT / 解析失败 / 没有 exp → 返回 ``default``（1800 秒）
    """
    payload = _jwt_payload(token)
    if not payload:
        return default
    exp = payload.get("exp")
    try:
        exp_ms = int(exp) * 1000
    except (TypeError, ValueError):
        return default
    if now_ms is None:
        import time

        now_ms = int(time.time() * 1000)
    ttl = (exp_ms - int(now_ms)) // 1000 - safety
    return ttl if ttl > 0 else 0
