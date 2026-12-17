# XwOps · 企业级 DevOps 平台

一套面向中小规模运维团队自建的 DevOps 平台，把 **CMDB、堡垒机、监控告警、日志检索、发布管理、AI 运维助手** 收进同一个控制台，替代「JumpServer + 一堆散落脚本 + 多个监控面板」的组合。

> 底座为开源项目 **DVAdmin3**（Django 4.2 + DRF + Vue3），在其之上做业务定制。
> 详见 `NOTICE` 与 `LICENSE`。

---

## 源码部署

使用 Docker Compose 从同一份源码构建前端、Django 和 Celery 镜像。前端编译产物随 nginx 镜像交付，后端通过 `./backend:/backend` 挂载源码。部署机器需要保留项目目录，并能访问基础镜像、npm 和 Python 依赖源。

## 功能模块

| 模块 | 能力 |
|---|---|
| **CMDB** | 机房 / 环境 / 业务线 / 服务器资产管理，Excel 批量导入 |
| **堡垒机** | Web SSH 终端、会话录像、命令审计、批量命令下发（CMDB 多选 + 手动 IP 兜底） |
| **监控** | Prometheus 数据源接入、指标查询、Grafana 大屏嵌入 |
| **告警** | 告警规则、通知渠道（邮件 / 企微 / 飞书）、告警组、告警事件、模板 |
| **日志** | 日志源管理、filebeat 采集配置下发与回显、日志检索 |
| **发布** | Jenkins 服务器接入、Job 目录树、构建发布、按角色的 Job 可见性授权 |
| **AI 运维助手** | 多供应商模型配置（BYOK）、智能问答、工具调用（只读优先 + 四道安全闸） |
| **系统管理** | 用户 / 角色 / 菜单 / 按钮权限 / 部门 / 字典 / 系统配置（DVAdmin 原生能力） |

---

## 技术栈

| 层 | 选型 |
|---|---|
| 后端 | Python 3.12 · Django 4.2.14 · DRF 3.15 · Channels 4.1 · Celery · uvicorn |
| 前端 | Vue 3 · Vite · TypeScript · Element Plus · fast-crud 1.21.2 · Pinia |
| 数据库 | MySQL 8.0 |
| 缓存 / 队列 | Redis 6.2.6 |
| 网关 | nginx（容器内） |
| 部署 | Docker Compose（5 个容器） |

---

## 目录结构

```
.
├── backend/                     # 后端源码
│   ├── application/             # Django 工程配置（settings / urls / asgi）
│   ├── conf/                    # 环境配置（env.example.py 为模板）
│   ├── dvadmin/
│   │   ├── system/              # DVAdmin 系统管理（上游）
│   │   ├── cmdb/ bastion/ monitor/ alert/ log/ jenkins/ aiagent/
│   │   │                        # ↑ 自研业务模块
│   │   └── utils/               # 公共基类 / 过滤器 / 中间件
│   ├── register_*.py            # 菜单按钮注册脚本（历史工具，见下方说明）
│   └── requirements.txt
├── web/                         # 前端源码（Vue3 + Vite）
├── docker_env/                  # nginx / mysql / redis / 监控 配置
├── init/01_seed_config.sql      # 初始化数据：菜单、角色、权限、字典、系统配置
├── logs/log/                    # 日志挂载点，只跟踪 .gitkeep
├── docker-compose.yml           # 编排 nginx、Django、Celery、MySQL、Redis
├── .env.example                 # Compose 变量模板
├── .gitignore                   # 排除本地配置、运行数据和构建产物
├── .dockerignore                # 限制 Docker 构建上下文
├── .gitattributes               # 统一换行符
├── LICENSE
├── NOTICE
└── README.md
```

## 首次部署

在装有 Docker 和 Compose 插件的 Linux 主机上执行。以下初始化步骤仅适用于新环境，不要在已有数据库上重复导入种子数据。

```bash
git clone https://github.com/yx119924/devops_system.git xwops
cd xwops
cp .env.example .env
cp backend/conf/env.example.py backend/conf/env.py
```

先按两份模板的注释配置本地参数，再启动服务。

- 将 `.env` 中的 `MYSQL_PASSWORD`、`REDIS_PASSWORD` 分别与 `backend/conf/env.py` 中的 `DATABASE_PASSWORD`、`REDIS_PASSWORD` 设为相同的值。
- 在 `backend/conf/env.py` 中分别生成 `SECRET_KEY`、`CREDENTIAL_ENCRYPTION_KEY`，妥善备份，升级时沿用原值。
- 在 `.env` 中设置至少 32 个字符的 `ALERT_WEBHOOK_SECRET`，并将 `backend/conf/env.py` 里的同名值改成空字符串，让环境变量生效。对接外部 Alertmanager 时使用同一密钥。`docker_env/alertmanager/` 和 `docker_env/prometheus/` 提供配置示例，监控服务独立部署。

```bash
docker compose config --quiet
docker compose up -d --build
docker compose ps
```

待 MySQL、Redis 就绪后，在仓库根目录依次执行迁移、初始化和检查。

```bash
docker exec dvadmin3-django python manage.py migrate
docker exec dvadmin3-django python manage.py init -y
docker exec -i dvadmin3-mysql sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" django-vue3-admin' \
  < init/01_seed_config.sql
docker exec dvadmin3-django python manage.py migrate_secrets --apply   # 凭据加密迁移

# 检查配置、表字段、接口挂载及运行时导入
docker exec dvadmin3-django python manage.py security_preflight
```

访问 `http://<服务器IP>:8080`，初始账号 `superadmin / admin123456`（**登录后立即修改**）。

---

## 更新部署

更新前备份数据库和两份本地配置。前后端保持在同一版本。前端代码或 Python 依赖有变化时执行 `docker compose up -d --build`。仅修改挂载的 Python 源码时，重启 Django 和 Celery 使改动生效。涉及数据库迁移时，按版本要求执行 `docker compose exec dvadmin3-django python manage.py migrate`。

`backend/register_*.py` 和 `backend/reg_*.py` 用于按模块维护菜单及按钮权限。首次安装以 `init/01_seed_config.sql` 为基础，后续新增模块按需补充对应权限。

## 许可

本项目基于 DVAdmin3（Apache License 2.0）二次开发，遵循同一许可。
上游声明见 `LICENSE` 与 `NOTICE`。
