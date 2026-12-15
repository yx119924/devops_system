# -*- coding: utf-8 -*-
"""KVM 管理系统 —— 视图

接口（都需登录，且显式挂 CustomPermission + MenuButton 校验）：

- ``GET /kvm/jump/``       返回同源中转地址（后端用 admin 账密向 KVM 换 token）
- ``GET /kvm/diagnose/``   配置自检（不调对方接口、不回传密码原文）

★ 与龙虾系统不同：KVM 只有一个 admin 账号，没有「按当前登录人换身份」的能力，
  所以这里是**共享账号单点** —— 所有拿到菜单权限的人都以 admin 进入 KVM。
  权限边界 = 菜单 / 按钮授权（register_kvm.py 按「服务器管理」的角色复制）。

★★ 为什么必须显式写 ``@permission_classes([CustomPermission])``：
  DRF 的 DEFAULT_PERMISSION_CLASSES 只有 IsAuthenticated —— 不挂 CustomPermission 时，
  任何登录用户直接调 /kvm/jump/ 就能拿到 admin 跳转地址（绕过菜单授权）。
  挂上后非超管必须持有 kvm:Jump / kvm:Diagnose 按钮权限才能调通。
"""

import logging
import os
import threading
import time

from django.conf import settings
from rest_framework.decorators import api_view, permission_classes

from dvadmin.utils.json_response import DetailResponse, ErrorResponse
from dvadmin.utils.permission import CustomPermission

from .services import (
    DEFAULT_TARGET_PATH,
    LOGIN_PATH,
    build_login_payload,
    build_portal_url,
    mask_secret,
    normalize_base_url,
    parse_login_response,
    token_cache_ttl,
)

logger = logging.getLogger(__name__)

CACHE_PREFIX = "kvm:sso:"

# 进程内兜底缓存：Redis 不可用时仍能少打几次对方登录接口
_MEM = {}
_MEM_LOCK = threading.Lock()


def _mem_get(key):
    with _MEM_LOCK:
        item = _MEM.get(key)
        if not item:
            return None
        val, expire_at = item
        if expire_at and expire_at < time.time():
            _MEM.pop(key, None)
            return None
        return val


def _mem_set(key, val, ttl):
    with _MEM_LOCK:
        if len(_MEM) > 500:
            _MEM.clear()
        _MEM[key] = (val, time.time() + ttl if ttl else 0)


def _cache_get(key):
    try:
        from django.core.cache import cache

        val = cache.get(key)
        if val:
            return val
    except Exception as exc:  # Redis 挂了不让接口失败
        logger.warning("KVM 系统：缓存读取失败，降级进程内缓存（%s）", exc)
    return _mem_get(key)


def _cache_set(key, val, ttl):
    if ttl <= 0:
        return
    _mem_set(key, val, ttl)
    try:
        from django.core.cache import cache

        cache.set(key, val, ttl)
    except Exception as exc:
        logger.warning("KVM 系统：缓存写入失败，仅保留进程内缓存（%s）", exc)


def _env(name, default=""):
    """配置取值：conf/env.py（经 settings）优先，回落 os.environ（docker compose 注入）。

    ★ 为什么加 os.environ 兜底：服务器上的 conf/env.py 被 .gitignore 忽略，
      git pull 不会更新它；只靠 settings 的话必须先手工把 KVM_* 抄进 env.py 才生效
      （龙虾系统 12-01 踩过这个坑）。有兜底后只需改 .env + up -d 即可。
      conf/env.py 里若显式配了，仍以它为准。
    """
    val = getattr(settings, name, "")
    if val in (None, ""):
        val = os.environ.get(name, default)
    return val


def _conf():
    """集中读取配置，缺项一律给安全默认值（避免 settings 里没写就 AttributeError）。"""
    try:
        timeout = int(_env("KVM_TIMEOUT", 8) or 8)
    except (TypeError, ValueError):
        timeout = 8
    return {
        "base": normalize_base_url(_env("KVM_BASE_URL")),
        "username": str(_env("KVM_USERNAME", "admin") or "admin").strip() or "admin",
        "password": str(_env("KVM_PASSWORD") or ""),
        "timeout": timeout,
        "target_path": str(_env("KVM_TARGET_PATH") or "").strip(),
        "portal_base": str(_env("KVM_PORTAL_BASE") or "").strip(),
        "portal_port": str(_env("KVM_PORTAL_PORT", "8082") or "8082").strip(),
    }


def _login(base, username, password, timeout):
    """用 admin 账密向 KVM 换取 access_token，返回 (ok, token, msg)。

    ★ 这里只记 username 与失败原因；密码与 token 一律不落日志。
    """
    import requests

    try:
        payload = build_login_payload(username, password)
    except ValueError as exc:
        return False, "", str(exc)

    url = base + LOGIN_PATH
    try:
        resp = requests.post(url, json=payload, timeout=timeout)
    except requests.RequestException as exc:
        logger.warning("KVM 系统：登录请求失败 user=%s err=%s", username, exc)
        return False, "", "连接 KVM 系统失败（%s）" % exc.__class__.__name__

    try:
        body = resp.json()
    except ValueError:
        body = None

    ok, token, msg = parse_login_response(body, resp.status_code)
    if ok:
        logger.info("KVM 系统：登录成功 user=%s", username)
    else:
        logger.warning("KVM 系统：登录失败 user=%s msg=%s", username, msg)
    return ok, token, msg


def _guess_portal_base(request):
    """没显式配 KVM_PORTAL_BASE 时，用「当前访问的主机名 + 中转端口」推导。

    例：浏览器访问 http://192.168.0.163:8080/ → 推导出 http://192.168.0.163:8082
    """
    try:
        host = (request.get_host() or "").split(":")[0]
        port = int(_env("KVM_PORTAL_PORT", 8082) or 8082)
        if host:
            return "http://%s:%d" % (host, port)
    except Exception:  # noqa: BLE001
        pass
    return ""


@api_view(["GET"])
@permission_classes([CustomPermission])
def jump(request):
    """返回「同源中转」跳转地址，前端用 window.open 打开。

    地址形如 ``http://<主机>:8082/kvm-login#token=..&to=%2F``：
    中转页写入 localStorage['kvm_token'] 后跳 /#/。

    ``?refresh=1`` 跳过缓存强制重新登录（token 被对方提前作废时的兜底）。

    ★ 日志只记 username 与是否命中缓存，**不记完整 URL**（里面带 token）。
    """
    conf = _conf()
    base = conf["base"]
    if not base:
        logger.error("KVM 系统：未配置 KVM_BASE_URL（检查 .env 与 compose 的 environment）")
        return ErrorResponse(msg="后端未配置 KVM 系统地址（.env 的 KVM_BASE_URL）")
    if not conf["username"] or not conf["password"]:
        logger.error("KVM 系统：未配置 KVM_USERNAME / KVM_PASSWORD（检查 .env）")
        return ErrorResponse(msg="后端未配置 KVM 登录账号（.env 的 KVM_USERNAME / KVM_PASSWORD）")

    portal = conf["portal_base"] or _guess_portal_base(request)
    if not portal:
        logger.error("KVM 系统：无法推导中转地址（KVM_PORTAL_BASE / KVM_PORTAL_PORT）")
        return ErrorResponse(msg="无法推导 KVM 中转地址（请配 .env 的 KVM_PORTAL_BASE）")

    force = str(request.GET.get("refresh", "")).strip().lower() in ("1", "true", "yes")
    cache_key = CACHE_PREFIX + conf["username"]
    token = "" if force else _cache_get(cache_key)
    reason = "cached"

    if not token:
        ok, token, msg = _login(base, conf["username"], conf["password"], conf["timeout"])
        if not ok:
            logger.warning("KVM 系统：跳转失败 user=%s msg=%s", conf["username"], msg)
            return ErrorResponse(msg="KVM 登录失败：%s" % msg)
        ttl = token_cache_ttl(token)
        if ttl > 0:
            _cache_set(cache_key, token, ttl)
        reason = "fresh"

    logger.info("KVM 系统：跳转 user=%s reason=%s", conf["username"], reason)
    return DetailResponse(data={
        "mode": "portal",
        "url": build_portal_url(portal, token, conf["target_path"]),
        "username": conf["username"],
    })


@api_view(["GET"])
@permission_classes([CustomPermission])
def diagnose(request):
    """配置自检（不调用对方接口、不返回密码原文），供排障用。"""
    conf = _conf()
    return DetailResponse(
        data={
            "baseUrl": conf["base"],
            "username": conf["username"],
            "secretConfigured": bool(conf["password"]),
            "secretMasked": mask_secret(conf["password"]),
            "targetPath": conf["target_path"] or DEFAULT_TARGET_PATH,
            "timeout": conf["timeout"],
            "portalBase": conf["portal_base"] or "(自动推导)",
            "portalPort": conf["portal_port"],
        }
    )
