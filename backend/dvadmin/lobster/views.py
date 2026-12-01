# -*- coding: utf-8 -*-
"""龙虾系统（研测运协同平台）—— 视图

只有一个接口 ``GET /lobster/sso-token/?path=/layout/xxx``：

- 免密可用 → 返回 ``mode=sso`` 与带 token 的 iframe 地址
- 免密不可用（未启用 / 未配密钥 / 对方报错）→ **降级**返回 ``mode=login``
  与不带 token 的目标页地址，前端照样能打开，只是需要用户登一次。

★ 降级不抛错是刻意设计：对方接口不稳定时，不能让「龙虾系统」整片菜单打不开。
"""

import logging
import threading
import time

from django.conf import settings
from rest_framework.decorators import api_view

from dvadmin.utils.json_response import DetailResponse, ErrorResponse

from .services import (
    EXTERNAL_LOGIN_PATH,
    build_frame_url,
    build_login_payload,
    cache_ttl_seconds,
    mask_secret,
    normalize_base_url,
    parse_login_response,
    resolve_remote_username,
)

logger = logging.getLogger(__name__)

CACHE_PREFIX = "lobster:sso:"

# 进程内兜底缓存：Redis 不可用时仍能少打几次对方接口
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
        logger.warning("龙虾系统：缓存读取失败，降级进程内缓存（%s）", exc)
    return _mem_get(key)


def _cache_set(key, val, ttl):
    if ttl <= 0:
        return
    _mem_set(key, val, ttl)
    try:
        from django.core.cache import cache

        cache.set(key, val, ttl)
    except Exception as exc:
        logger.warning("龙虾系统：缓存写入失败，仅保留进程内缓存（%s）", exc)


def _conf():
    """集中读取配置，缺项一律给安全默认值（避免 settings 里没写就 AttributeError）。"""
    try:
        timeout = int(getattr(settings, "LOBSTER_TIMEOUT", 8) or 8)
    except (TypeError, ValueError):
        timeout = 8
    return {
        "base": normalize_base_url(getattr(settings, "LOBSTER_BASE_URL", "")),
        "enabled": bool(getattr(settings, "LOBSTER_SSO_MODE", False)),
        "secret": str(getattr(settings, "LOBSTER_SECRET_BASE64", "") or ""),
        "mapping": getattr(settings, "LOBSTER_USER_MAP", {}) or {},
        "timeout": timeout,
    }


def _fetch_token(base, username, secret, timeout):
    """调用对方 externalLogin，返回 (ok, token, expires_at_ms, msg)。

    ★ 这里只记 username 与失败原因；token 与 secret 一律不落日志。
    """
    import requests

    try:
        payload = build_login_payload(username, secret)
    except ValueError as exc:
        return False, "", 0, str(exc)

    url = base + EXTERNAL_LOGIN_PATH
    try:
        resp = requests.post(url, json=payload, timeout=timeout)
    except requests.RequestException as exc:
        logger.warning("龙虾系统：externalLogin 请求失败 user=%s err=%s", username, exc)
        return False, "", 0, "连接对方系统失败（%s）" % exc.__class__.__name__

    try:
        body = resp.json()
    except ValueError:
        body = None

    ok, token, expires_at, msg = parse_login_response(body, resp.status_code)
    if ok:
        logger.info("龙虾系统：externalLogin 成功 user=%s expiresAt=%s", username, expires_at)
    else:
        logger.warning("龙虾系统：externalLogin 失败 user=%s msg=%s", username, msg)
    return ok, token, expires_at, msg


@api_view(["GET"])
def sso_token(request):
    """取 iframe 地址（免密优先，失败降级到人工登录）。"""
    target = request.GET.get("path", "")
    conf = _conf()
    base = conf["base"]

    def _fallback(reason, configured=False):
        return DetailResponse(
            data={
                "mode": "login",
                "url": build_frame_url(base, target),
                "expiresAt": 0,
                "configured": configured,
                "reason": reason,
            }
        )

    # ★ 地址是唯一必填项：.env 里没配就什么也拼不出来，必须明确报错，
    #   不能静默返回一个 "/#/layout/xxx" 这种没有主机的地址。
    if not base:
        logger.error("龙虾系统：未配置 LOBSTER_BASE_URL（检查 .env 与 compose 的 environment）")
        return ErrorResponse(msg="后端未配置龙虾系统地址（.env 的 LOBSTER_BASE_URL）")

    if not conf["enabled"]:
        return _fallback("免密模式未启用（对方前端尚未支持 token 参数）")

    if not conf["secret"]:
        logger.warning("龙虾系统：LOBSTER_SSO_MODE 已开启但 LOBSTER_SECRET_BASE64 为空")
        return _fallback("后端未配置密钥（LOBSTER_SECRET_BASE64）", configured=True)

    local_user = getattr(request.user, "username", "") or ""
    remote_user = resolve_remote_username(local_user, conf["mapping"])
    if not remote_user:
        return _fallback("当前账号没有对应的龙虾系统用户名")

    cache_key = CACHE_PREFIX + remote_user
    token = _cache_get(cache_key)
    if token:
        return DetailResponse(
            data={
                "mode": "sso",
                "url": build_frame_url(base, target, token),
                "expiresAt": 0,
                "configured": True,
                "reason": "cached",
            }
        )

    ok, token, expires_at, msg = _fetch_token(
        base, remote_user, conf["secret"], conf["timeout"]
    )
    if not ok:
        # 关键：失败也返回可用地址，只是退回人工登录
        return _fallback("免密获取失败：%s" % msg, configured=True)

    _cache_set(cache_key, token, cache_ttl_seconds(expires_at))
    return DetailResponse(
        data={
            "mode": "sso",
            "url": build_frame_url(base, target, token),
            "expiresAt": expires_at,
            "configured": True,
            "reason": "fresh",
        }
    )


@api_view(["GET"])
def sso_diagnose(request):
    """配置自检（不调用对方接口、不返回密钥原文），供排障用。"""
    conf = _conf()
    return DetailResponse(
        data={
            "baseUrl": conf["base"],
            "ssoMode": conf["enabled"],
            "secretConfigured": bool(conf["secret"]),
            "secretMasked": mask_secret(conf["secret"]),
            "timeout": conf["timeout"],
            "mappingCount": len(conf["mapping"]) if isinstance(conf["mapping"], dict) else 0,
        }
    )
