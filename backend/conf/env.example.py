# -*- coding: utf-8 -*-
"""
XwOps 环境配置模板。

用法：
    cp backend/conf/env.example.py backend/conf/env.py
然后把下面所有 CHANGE_ME 换成你自己的值。

★ 本文件必须存在，否则 backend 启动时会 ImportError
  （application/settings.py 里有 `from conf.env import *`，
    bastion/crypto.py 里有 `from conf.env import CREDENTIAL_ENCRYPTION_KEY`）。
★ 真实值只写在 conf/env.py，该文件已被 .gitignore 忽略，绝不要提交。
"""
import os

from application.settings import BASE_DIR

# ================================================= #
# *************** MySQL 数据库配置 ***************** #
# ================================================= #
DATABASE_ENGINE = "django.db.backends.mysql"
DATABASE_NAME = "django-vue3-admin"      # 库名（含连字符，SQL 里需用反引号）
DATABASE_HOST = "dvadmin3-mysql"         # ★ 容器间通信用 compose 服务名，不要写 localhost
DATABASE_PORT = 3306
DATABASE_USER = "root"
DATABASE_PASSWORD = "CHANGE_ME_DB_PASSWORD"   # ★ 必改：与 .env 的 MYSQL_PASSWORD 一致

TABLE_PREFIX = "dvadmin_"

# ================================================= #
# ******************* Redis 配置 ****************** #
# ================================================= #
REDIS_DB = 1
CELERY_BROKER_DB = 3
REDIS_PASSWORD = "CHANGE_ME_REDIS_PASSWORD"   # ★ 必改：与 .env 的 REDIS_PASSWORD 一致
REDIS_HOST = "dvadmin3-redis"                 # ★ 容器间通信用 compose 服务名
REDIS_URL = f'redis://:{REDIS_PASSWORD or ""}@{REDIS_HOST}:6379'

# ★★ REDIS_DB / REDIS_URL 还会被 application/settings.py 用来组装 CACHES
#    （平台默认缓存）。Webhook 的「短时去重 / 每分钟限流」依赖共享缓存：
#    若缓存退化为 LocMemCache，uvicorn 多个 worker 各有独立内存，去重与限流会
#    静默失效（不报错，但形同虚设）。可用 manage.py security_preflight 自检。

# ================================================= #
# ************* 告警 Webhook 认证密钥 ************** #
# ================================================= #
# ★ v1.1.0 起：/api/alert/webhook/receiver/ 要求 Bearer 认证。
#   长度必须 >= 32 字符，否则平台一律返回 503「告警接收密钥未配置」，
#   导致 Alertmanager 推来的告警被全部丢弃。
#   必须与 docker_env/alertmanager/alertmanager.yml 的
#   http_config.authorization.credentials 保持一致。
#
#   ★★ 优先级：**本文件的值优先于** compose 环境变量 ALERT_WEBHOOK_SECRET。
#      webhook.py 读的是 `getattr(settings, 'ALERT_WEBHOOK_SECRET', '') or os.environ.get(...)`，
#      只有这里为空串时才会去读环境变量。
#      ⇒ 下面这个占位串有 34 字符，**能通过 ≥32 的长度检查**，security_preflight 不会报，
#        若你只在 `.env` 里填了真值，平台仍拿占位串比对，Alertmanager 推来会是
#        **401「认证失败」**（不是 503，极易误判成「密钥没配」）。
#      ⇒ 要么这里也填同一个真值，要么把整行改成 ALERT_WEBHOOK_SECRET = ""
#        （留空 = 让 compose 环境变量生效）。
#
#   生成一个：python -c "import secrets; print(secrets.token_urlsafe(32))"
ALERT_WEBHOOK_SECRET = "CHANGE_ME_AT_LEAST_32_CHARS_RANDOM"

# ================================================= #
# ******************* 会话密钥 ******************** #
# ================================================= #
# ★ v1.1.0 起 application/settings.py 的 SECRET_KEY 会优先取这里的值。
#   不配置则退化为仓库里的占位串（django-insecure-CHANGE-ME-...），
#   等于把签名密钥公开在源码里。
#   ★ 更换它会让所有已签发的 JWT 立即失效（用户需重新登录），
#     也会影响 WebSocket 的 token 解码（consumers.py 用同一个密钥），
#     两者同步失效，属预期行为。
#   ★ 它与 CREDENTIAL_ENCRYPTION_KEY 相互独立，更换不影响已保存的凭据。
#
#   生成一个：python -c "import secrets; print(secrets.token_urlsafe(50))"
SECRET_KEY = "CHANGE_ME_RANDOM_SECRET_KEY"

# ================================================= #
# ********** 凭据加密密钥（堡垒机 / Jenkins / 日志源）*******
# ================================================= #
# ★★★ 必改，且务必离线备份 —— 换了它，所有已保存的 SSH 密码 /
#     Jenkins Token / ES 密码都将无法解密（表现为「凭据失效」）。
# 生成方法（在 backend 容器内执行）：
#   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
CREDENTIAL_ENCRYPTION_KEY = "CHANGE_ME_FERNET_KEY_44_CHARS_BASE64"

# ================================================= #
# ****************** 功能启停 ********************* #
# ================================================= #
DEBUG = False                 # ★ 生产环境必须为 False
ENABLE_LOGIN_ANALYSIS_LOG = False   # 内网无外网时关闭，避免登录时卡住
LOGIN_NO_CAPTCHA_AUTH = False       # 正式环境建议保留验证码

# ================================================= #
# ************** 龙虾系统（研测运协同）************** #
# ================================================= #
# 需求：在 XwOps 侧边栏加一级目录「龙虾系统」，内嵌对方平台的若干页面。
# 对方是 gin-vue-admin v3，地址 10.88.1.62:18080，支持外部免密登录：
#   POST /api/base/externalLogin  {username, secretBase64} -> {code:0, data:{token, expiresAt}}
# 后续请求带 header  X-Token: <JWT>，token 有效期 7 天。
#
# ★★★ 安全红线：secretBase64 是**全局共享密钥**，拿到它就能以任意用户
#      （含对方 admin）身份登录。它只能存在本文件（已 .gitignore），
#      严禁写进前端代码、URL、日志、Git 仓库、聊天记录。
#      views.py 打印它时只走 services.mask_secret()。
# ★★★ 地址与密钥**统一从 .env 读取**（docker compose 注入的环境变量），
#     代码里不再写死副本。改值请改 `~/aichem/xwops/.env`，然后：
#       docker compose up -d dvadmin3-django     ← 必须是 up -d，restart 不重读 environment
#     本文件只保留「怎么读」，不要在这里写死 url/密钥。
# ★★★ LOBSTER_SECRET_BASE64 是对方系统的**全局共享密钥**，能冒充任意用户（含 admin）。
#     严禁进前端代码 / URL / 日志 / Git 仓库 / 聊天记录。
# ★ LOBSTER_SSO_MODE 默认 false：对方前端支持从 URL 读 token 后再置 true。
LOBSTER_BASE_URL = os.environ.get("LOBSTER_BASE_URL", "")
LOBSTER_SECRET_BASE64 = os.environ.get("LOBSTER_SECRET_BASE64", "")
LOBSTER_SSO_MODE = str(os.environ.get("LOBSTER_SSO_MODE", "false")).strip().lower() in (
    "1", "true", "yes", "on")

try:
    LOBSTER_TIMEOUT = int(os.environ.get("LOBSTER_TIMEOUT") or 8)
except (TypeError, ValueError):
    LOBSTER_TIMEOUT = 8

# 对方「自动登录」的两种实现，由 LOBSTER_LOGIN_PAGE 是否为空决定：
#   留空（默认）→ 入口拦截模式，跳转地址形如：
#       {LOBSTER_BASE_URL}/?username=xxx&secretBase64=xxx#/layout/dashboard
#       ★ 需对方在 App 启动入口读 location.search 完成登录（用户完全无感）
#   填值（如 /external-login.html）→ 跳板页模式，跳转地址形如：
#       {LOBSTER_BASE_URL}/external-login.html?username=xxx&secretBase64=xxx&redirect=/layout/dashboard
#       ★ 需对方在该页面静默登录后 location.replace(redirect)
LOBSTER_LOGIN_PAGE = os.environ.get("LOBSTER_LOGIN_PAGE", "")

# 登录完成后落到对方哪个页面（hash 路由）。留空用 services.py 的 /layout/dashboard。
LOBSTER_TARGET_PATH = os.environ.get("LOBSTER_TARGET_PATH", "")

# 同源中转地址（★ 推荐形态，2026-12-01 起）。
# 由 nginx 的 8081 server 块把对方系统整站反代过来，中转页与之同源，
# 因此能直接写对方要读的 localStorage —— **不需要对方改任何代码**。
#   留空 → 自动推导为 http://<当前访问主机名>:<LOBSTER_PORTAL_PORT>
#   填值 → 例 http://192.168.0.163:8081
LOBSTER_PORTAL_BASE = os.environ.get("LOBSTER_PORTAL_BASE", "")
LOBSTER_PORTAL_PORT = os.environ.get("LOBSTER_PORTAL_PORT", "8081")

# XwOps 登录名 → 对方 username。默认同名直通，只有命名不一致的个例才需要配。
#   例：LOBSTER_USER_MAP = {"ye.xiang": "yexiang"}
LOBSTER_USER_MAP = {}

# ================================================= #
# 资产管理 → KVM管理（KVM Manager）单点跳转
# ================================================= #
# 对方是 FastAPI + Vue3 的 KVM 管理平台，只有一个 admin 账号：
#   POST /api/auth/login  {username, password} -> {access_token}
#   前端把 access_token 存 localStorage['kvm_token']，后续请求带 Authorization: Bearer
#
# ★★★ KVM_PASSWORD 是 KVM 系统的管理员密码：只能存在服务器 .env 或本文件（已 .gitignore），
#     严禁写进前端代码、URL、日志、Git 仓库、聊天记录。
# ★★★ 地址、账号、密码统一从 .env 读取（docker compose 注入的环境变量），代码里不写死。
#     改值请改 ~/aichem/xwops/.env，然后：
#       docker compose up -d dvadmin3-django     ← 必须是 up -d，restart 不重读 environment
# ★ 同源中转（必须）：nginx 8082 端口整站反代 KVM，中转页 /kvm-login 与反代站点同源，
#   才能写对方要读的 localStorage['kvm_token'] —— 不需要 KVM 系统改任何代码。
KVM_BASE_URL = os.environ.get("KVM_BASE_URL", "")
KVM_USERNAME = os.environ.get("KVM_USERNAME", "admin") or "admin"
KVM_PASSWORD = os.environ.get("KVM_PASSWORD", "")

try:
    KVM_TIMEOUT = int(os.environ.get("KVM_TIMEOUT") or 8)
except (TypeError, ValueError):
    KVM_TIMEOUT = 8

# 登录后落到 KVM 前端哪个 hash 路由（留空默认 "/"，即 /#/ 首页）
KVM_TARGET_PATH = os.environ.get("KVM_TARGET_PATH", "")

# 同源中转地址：留空 → 自动推导为 http://<当前访问主机名>:<KVM_PORTAL_PORT>
KVM_PORTAL_BASE = os.environ.get("KVM_PORTAL_BASE", "")
KVM_PORTAL_PORT = os.environ.get("KVM_PORTAL_PORT", "8082")


# ★★ 必须改成实际访问用的主机名/IP，不能留 ["*"] —— `manage.py security_preflight` 会直接拦下。
#   例：ALLOWED_HOSTS = ["192.168.1.50", "xwops.example.com", "127.0.0.1", "localhost"]
#   ★ 端口不用写：nginx 用 `proxy_set_header Host $http_host` 原样透传浏览器地址（含端口），
#     而 Django 校验时会自动忽略端口。
#   ★ "127.0.0.1" 必须在列表里 —— 容器内的健康检查（curl/docker exec 打 127.0.0.1:8000）
#     带的 Host 就是它，不在列表会被判 Host 非法。
ALLOWED_HOSTS = ["*"]
COLUMN_EXCLUDE_APPS = []
