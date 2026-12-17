# XwOps 部署与升级

[返回项目首页](../README.md) · [注册功能菜单](#注册功能菜单) · [升级](#升级)

## 首次部署

在安装了 Docker 和 Compose 插件的 Linux 主机上执行。构建过程需要访问基础镜像、npm 和 Python 依赖源。[Compose 配置](../docker-compose.yml)将 `backend/` 挂载到 Django 和 Celery 容器，部署后请保留项目目录。

### 1. 准备配置

```bash
git clone https://github.com/yx119924/devops_system.git xwops
cd xwops
cp .env.example .env
cp backend/conf/env.example.py backend/conf/env.py
```

按 [Compose 变量模板](../.env.example)和 [Django 配置模板](../backend/conf/env.example.py)替换占位值：

| 配置 | 填写方式 |
| --- | --- |
| MySQL、Redis | `.env` 的 `MYSQL_PASSWORD`、`REDIS_PASSWORD` 分别与 `backend/conf/env.py` 的 `DATABASE_PASSWORD`、`REDIS_PASSWORD` 保持一致。 |
| 应用签名与凭据加密 | 在 `backend/conf/env.py` 中分别设置随机的 `SECRET_KEY` 和 Fernet 格式的 `CREDENTIAL_ENCRYPTION_KEY`。备份密钥，升级时保留原值，否则可能无法解密已保存的凭据。 |
| 告警接收 | 在 `.env` 设置至少 32 个字符的随机 `ALERT_WEBHOOK_SECRET`，并在 `backend/conf/env.py` 中设为 `ALERT_WEBHOOK_SECRET = ""`，使环境变量生效。外部 Alertmanager 使用相同密钥。 |

Prometheus 和 Alertmanager 需独立部署，可参考 [Prometheus 配置](../docker_env/prometheus/)和 [Alertmanager 配置](../docker_env/alertmanager/)。如需接入研测运协同平台或 KVM 管理系统，请在 `.env` 中按实际环境填写 `LOBSTER_*` 或 `KVM_*`，并核对 Nginx 代理目标。

### 2. 构建并启动

```bash
docker compose config --quiet
docker compose up -d --build
docker compose ps
```

### 3. 初始化数据库

**以下命令仅用于全新环境。** 等待 MySQL、Redis 就绪后，在仓库根目录执行。已有数据库请跳到[升级](#升级)，不要重复执行 `init -y` 或导入[种子数据](../init/01_seed_config.sql)。

```bash
docker compose exec dvadmin3-django python manage.py migrate
docker compose exec dvadmin3-django python manage.py init -y
docker compose exec -T dvadmin3-mysql sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" django-vue3-admin' \
  < init/01_seed_config.sql
docker compose exec dvadmin3-django python manage.py migrate_secrets --apply
docker compose exec dvadmin3-django python manage.py security_preflight
```

访问 `http://<服务器IP>:8080`，使用初始账号 `superadmin`、密码 `admin123456` 登录，立即修改密码。

## 注册功能菜单

种子数据只包含基础菜单。若缺少下列入口，按需运行对应脚本。先用 `--dry-run` 预览菜单、按钮和角色授权，确认后去掉该参数执行。以巡检中心为例：

```bash
docker compose exec dvadmin3-django python register_inspection.py --dry-run
docker compose exec dvadmin3-django python register_inspection.py
```

| 功能 | 注册脚本 |
| --- | --- |
| 流水线编排、执行记录 | [register_release.py](../backend/register_release.py) |
| 版本记录 | [register_release_version.py](../backend/register_release_version.py) |
| Jenkins 构建记录 | [register_jenkins_build_record.py](../backend/register_jenkins_build_record.py) |
| 文件传输 | [register_transfer.py](../backend/register_transfer.py) |
| 巡检日报、周报 | [register_inspection.py](../backend/register_inspection.py) |
| KVM 管理 | [register_kvm.py](../backend/register_kvm.py) |
| 研测运协同 | [register_lobster.py](../backend/register_lobster.py) |

注册后在角色管理中核对菜单和按钮权限，重新登录验证。

## 升级

先备份数据库、`.env` 和 `backend/conf/env.py`，再将前后端源码更新到同一版本。在仓库根目录按改动选择操作：

- 前端、Python 依赖或 Compose 配置有变更：执行 `docker compose up -d --build`。修改 `.env` 中注入容器的环境变量后，也需要用 `docker compose up -d` 重新创建受影响的容器。
- 仅修改挂载的 Python 代码：执行 `docker compose restart dvadmin3-django dvadmin3-celery`。
- 版本包含数据库迁移：执行 `docker compose exec dvadmin3-django python manage.py migrate`。有新增菜单时，按上表[注册功能菜单](#注册功能菜单)。

最后用 `docker compose ps` 查看服务状态，执行 `docker compose exec dvadmin3-django python manage.py security_preflight` 检查配置和数据库结构。
