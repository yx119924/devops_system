# XwOps 部署与升级手册

[项目首页](../README.md) · [首次部署](#首次部署) · [升级](#升级) · [注册功能菜单](#注册功能菜单) · [模块接入](#模块接入) · [验收与排障](#验收与排障) · [回退](#回退)

| 现场情况 | 从哪里开始 | 完成标志 |
| --- | --- | --- |
| 新主机、新空库 | [首次部署](#首次部署) → 查缺口 → 注册需要的模块 → 接入数据源 | 普通账号能看到授权菜单、查询数据并执行允许的操作 |
| 已经在用，连续升级或跨过了几个版本 | [升级](#升级) → [核对现状](#核对现状) → 只补缺项 | 迁移无待执行项，原有用户、配置和权限范围符合预期 |
| 代码已更新，只有某个页面缺失或按钮不可用 | [核对现状](#核对现状) → 查[脚本清单](#注册功能菜单) | 当前角色同时具备父目录、子菜单和所需按钮权限 |

**不要在已有数据库执行 `init -y` 或重新导入种子 SQL。** [01_seed_config.sql](../init/01_seed_config.sql) 会先删除部门、角色、菜单、按钮、菜单字段、两类角色授权、字典、系统配置和接口白名单共 10 张表中的数据。它不包含用户和业务数据，不能用作备份。

`migrate` 负责表结构，`init -y` 负责框架初始数据，种子 SQL 提供一份基础配置，注册脚本补菜单和授权。启动容器不会自动完成这些步骤，注册成功也不会自动接入真实资产和外部服务。

## 首次部署

### 1. 准备环境

以下命令用于 Linux、Bash 和 Docker Compose 插件，均从仓库根目录执行。构建机要能拉取基础镜像并访问 Dockerfile 指定的 npm、apt 和 Python 软件源。前端使用仓库锁文件构建，后端挂载本地源码，运行期间保留整个项目目录。

```bash
docker version
docker compose version
git clone https://github.com/yx119924/devops_system.git xwops
cd xwops
git rev-parse HEAD
cp .env.example .env
cp backend/conf/env.example.py backend/conf/env.py
```

先检查[编排文件](../docker-compose.yml)和 [Nginx 配置](../docker_env/nginx/my.conf)。默认网络为 `172.31.0.0/16`。如与现网冲突，一起修改子网、五个服务的固定地址和 Nginx 中指向 Django 的两处代理地址。

| Compose 服务 | 用途及默认入口 | 本机需保留的内容 |
| --- | --- | --- |
| `dvadmin3-web` | Nginx + Vue，主站 `8080`；研测运、KVM 代理分别占用 `8081`、`8082` | `docker_env/nginx/`、`backend/media/`；前端产物在镜像内 |
| `dvadmin3-django` | Django / ASGI，本机 `127.0.0.1:8000` | `backend/`、`logs/log/` |
| `dvadmin3-celery` | 异步任务和定时调度，worker 与 beat 在同一容器 | 与 Django 共用后端源码和日志目录 |
| `dvadmin3-mysql` | MySQL 8，本机 `127.0.0.1:3306` | `docker_env/mysql/data/`，默认库 `django-vue3-admin` |
| `dvadmin3-redis` | Redis 缓存、队列和通道，本机 `127.0.0.1:6379` | `docker_env/redis/data/` 及 `redis.conf` |

两个可选代理默认已映射端口。没有接入计划时，移除本地编排中的对应端口映射或限制访问；不注册菜单不会关闭端口。

### 2. 配置应用

只编辑本地 `.env` 和 `backend/conf/env.py`，对照 [Compose 模板](../.env.example)与 [Django 模板](../backend/conf/env.example.py)。

| 参数 | 设置和检查方法 |
| --- | --- |
| MySQL | `.env` 的 `MYSQL_PASSWORD` 与 `env.py` 的 `DATABASE_PASSWORD` 一致。默认主机 `dvadmin3-mysql`，端口 `3306`，库名和导入命令保持一致。 |
| Redis | 两处 `REDIS_PASSWORD` 一致，主机 `dvadmin3-redis`。密码会拼入连接 URL 和启动命令，建议使用独立的随机十六进制字符串。 |
| Django | 使用独立的随机 `SECRET_KEY`，设置 `DEBUG = False`。**将默认 `ALLOWED_HOSTS = ["*"]` 改掉**，例如 `ALLOWED_HOSTS = ["ops.example.com", "127.0.0.1", "localhost"]`，替换成实际访问域名、IP，不带协议和端口。 |
| 凭据加密 | `CREDENTIAL_ENCRYPTION_KEY` 必须是 Fernet 密钥。与数据库一起做配套备份，升级沿用原值；临时生成的新值无法解密原有凭据。 |
| 告警接收 | `.env` 写入至少 32 位随机 `ALERT_WEBHOOK_SECRET`，`env.py` 设为 `ALERT_WEBHOOK_SECRET = ""`。非空 Python 配置优先，即使是模板占位串。暂不接告警也要配置，预检会校验长度。 |
| 外部系统 | 只启用实际使用的 `LOBSTER_*`、`KVM_*`。模板中的地址不是现场配置，见[模块接入](#模块接入)。 |

新环境可在有 Python 3 的可信终端生成随机值。下面第一条每次产生一个独立值，数据库、Redis、签名和告警密钥分别生成；第二条仅用于凭据加密。不要把输出提交到仓库。

```bash
python3 -c 'import secrets; print(secrets.token_hex(32))'
python3 -c 'import secrets,base64; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())'
```

### 3. 先启动存储服务

```bash
docker compose config --quiet
docker compose build
docker compose up -d dvadmin3-mysql dvadmin3-redis
docker compose ps
docker compose exec -T dvadmin3-mysql sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot -N -e "SELECT 1" django-vue3-admin'
docker compose run --rm --no-deps -T dvadmin3-django python -c 'from application.settings import REDIS_URL; from redis import Redis; assert Redis.from_url(REDIS_URL, socket_connect_timeout=5, socket_timeout=5).ping(); print("PONG")'
```

MySQL 返回 `1`，Redis 返回 `PONG` 后继续。首次创建数据目录需要时间，连接失败先看 `docker compose logs --tail=80 dvadmin3-mysql dvadmin3-redis`，排除密码、挂载权限和端口问题后重新检查。

### 4. 只在空库初始化一次

先启动 Django，暂不启动 Web 和任务调度。分步执行，任一步报错都先定位，尤其不要在初次导入中断后把一半初始化的库当成正常环境。

```bash
docker compose up -d dvadmin3-django
docker compose exec -T dvadmin3-django python manage.py check
docker compose exec -T dvadmin3-django python manage.py migrate --plan
docker compose exec -T dvadmin3-django python manage.py migrate --noinput
docker compose exec -T dvadmin3-django python manage.py init -y
docker compose exec -T dvadmin3-mysql sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot django-vue3-admin' \
  < init/01_seed_config.sql
```

下一步先[核对现状](#核对现状)，再按[注册功能菜单](#注册功能菜单)补齐需要的模块。新库没有历史凭据时无需直接执行 `migrate_secrets --apply`。完成后按[启动与检查](#启动与检查)开放主站。

## 升级

### 1. 确定版本跨度和维护窗口

在现有部署目录记录当前版本，再获取准备上线的版本。下面以 `origin/main` 为例，生产可改成已审核的标签或提交。保留当前终端中的 `target` 和 `backup` 变量。

```bash
git status --short
git fetch origin main
target=$(git rev-parse origin/main)
git log --oneline HEAD.."$target"
git diff --name-status HEAD "$target" -- backend/ web/ docker_env/ docker-compose.yml .env.example init/
docker compose ps
docker compose exec -T dvadmin3-django python manage.py showmigrations --plan
```

先处理本地改动，特别是现场修改过的 `my.conf`。跨版本不能只看两次提交之间新增的脚本，过去跳过的注册仍可能缺失。在旧环境保存[现状查询](#核对现状)结果，升级后再比较。

### 2. 备份并暂停写入

等构建、发布、命令下发和文件传输完成，通知 SSH 会话用户。以下为有停机窗口的完整升级示例。确认维护窗口后暂停入口和应用，保留 MySQL、Redis；另有写入端时也要暂停。备份目录位于仓库外，限制访问并另存一份到其他存储。

```bash
umask 077
backup="$HOME/xwops-backups/$(date +%Y%m%d-%H%M%S)"
mkdir -p "$backup"
git rev-parse HEAD > "$backup/revision.txt"
docker compose images > "$backup/images.txt"
cp .env backend/conf/env.py docker-compose.yml "$backup/"
cp -a docker_env/nginx "$backup/nginx"
docker compose stop dvadmin3-web dvadmin3-celery dvadmin3-django
docker compose exec -T dvadmin3-mysql sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysqldump -uroot --single-transaction --quick --no-tablespaces --set-gtid-purged=OFF django-vue3-admin' \
  > "$backup/database.sql" && test -s "$backup/database.sql" && tail -n 1 "$backup/database.sql"
if [ -d backend/media ]; then cp -a backend/media "$backup/media"; fi
```

在执行下一条命令前检查 `mysqldump` 退出状态、备份文件大小和末尾的完成标记。备份还原演练应在独立空库完成。另存自定义 Compose 覆盖文件、外部存储和现场配置。**备份失败就停止升级**，用旧版本恢复服务。默认镜像标签会复用，需要快速回退时提前保留旧镜像。

### 3. 更新代码、配置和表结构

```bash
git merge --ff-only "$target"
git diff "$(cat "$backup/revision.txt")" HEAD -- .env.example backend/conf/env.example.py docker-compose.yml
```

只合并模板新增项，保留本地密码、两把应用密钥和已配置的服务地址。若不能快进合并，先核对本地分支，不要强制覆盖。MySQL 已初始化的数据目录不会因为改 `.env` 而自动修改库内密码。

```bash
docker compose config --quiet
docker compose build
docker compose up -d --no-deps dvadmin3-django
docker compose exec -T dvadmin3-django python manage.py check
docker compose exec -T dvadmin3-django python manage.py migrate --plan
docker compose exec -T dvadmin3-django python manage.py migrate --noinput
docker compose exec -T dvadmin3-django python manage.py migrate_secrets
```

`migrate_secrets` 默认检查通知渠道、ES 历史密钥，并校验 SSH、Jenkins 凭据。出现解密失败先找回原密钥；仅在报告有待迁移项且备份可用时，执行 `docker compose exec -T dvadmin3-django python manage.py migrate_secrets --apply`，再检查一次，预期待迁移数为 0。不要附加 `--redact-history`，它与 `--apply` 同用会改写历史操作日志。

接着执行[核对现状](#核对现状)，按缺口补注册，再[启动与检查](#启动与检查)。没有待执行迁移，只表示表结构迁移已登记，不能据此判断菜单齐全。

### 4. 小版本按变更选择操作

以下是只变更单项时的最小操作，适用于未执行上面完整停机流程的环境。多项同时变化时优先走完整流程。

| 改动 | 操作 |
| --- | --- |
| 仅前端 | `docker compose up -d --build --no-deps dvadmin3-web`，刷新浏览器核对新页面 |
| 仅挂载的 Python 代码或 `env.py`，无新依赖和迁移 | `docker compose restart dvadmin3-django dvadmin3-celery`，会中断现有会话 |
| `.env` 中注入应用的变量 | `docker compose up -d --no-deps dvadmin3-django dvadmin3-celery`，单纯 `restart` 不会重读容器环境 |
| 仅 Nginx 挂载配置 | `docker compose exec -T dvadmin3-web nginx -t` 通过后再 `docker compose exec -T dvadmin3-web nginx -s reload`；端口映射变化需重建 Web 容器 |
| Python 依赖、镜像、数据模型、跨版本升级 | 按完整流程构建、检查迁移和注册差异；数据库或 Redis 自身版本升级另做数据兼容性演练 |
| 仅文档、截图 | 无需部署 |

## 核对现状

以下查询只读，使用默认库名和 `dvadmin_` 表前缀。第一组给出基础计数和角色，第二组按路径检查功能，最后一组列出实际授权。最后一组的 `ops` 可换成需要验收的角色 key。

```bash
docker compose exec -T dvadmin3-mysql sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot --default-character-set=utf8mb4 -t django-vue3-admin' <<'SQL'
SELECT (SELECT COUNT(*) FROM dvadmin_system_menu) AS menus,
       (SELECT COUNT(*) FROM dvadmin_system_menu_button) AS buttons,
       (SELECT COUNT(*) FROM dvadmin_system_role) AS roles;
SELECT id, `key`, name, status FROM dvadmin_system_role ORDER BY id;

WITH expected AS (
  SELECT '/logSearch' AS path, 4 AS expected_buttons UNION ALL
  SELECT '/logCollect', 13 UNION ALL SELECT '/ai-model', 9 UNION ALL
  SELECT '/ai-chat', 7 UNION ALL SELECT '/transfer', 0 UNION ALL
  SELECT '/jenkins-build', 4 UNION ALL SELECT '/releasePipeline', 11 UNION ALL
  SELECT '/releaseRun', 5 UNION ALL SELECT '/releaseVersion', 10 UNION ALL
  SELECT '/inspectionDaily', 3 UNION ALL SELECT '/inspectionWeekly', 3 UNION ALL
  SELECT '/kvm', 2 UNION ALL SELECT '/monitor/lobster', 2
)
SELECT e.path, m.id, m.name, m.status, m.visible, e.expected_buttons,
       COUNT(b.id) AS actual_buttons, COUNT(DISTINCT b.value) AS unique_codes
FROM expected e LEFT JOIN dvadmin_system_menu m ON m.web_path = e.path
LEFT JOIN dvadmin_system_menu_button b ON b.menu_id = m.id
GROUP BY e.path, m.id, m.name, m.status, m.visible, e.expected_buttons ORDER BY e.path;

SELECT r.`key`, m.web_path, CASE WHEN rm.id IS NULL THEN 'NO' ELSE 'YES' END AS menu_granted,
       b.value, b.api, b.method, CASE WHEN rb.id IS NULL THEN 'NO' ELSE 'YES' END AS button_granted
FROM dvadmin_system_role r CROSS JOIN dvadmin_system_menu m
LEFT JOIN dvadmin_role_menu_permission rm ON rm.menu_id=m.id AND rm.role_id=r.id
LEFT JOIN dvadmin_system_menu_button b ON b.menu_id=m.id
LEFT JOIN dvadmin_role_menu_button_permission rb ON rb.menu_button_id=b.id AND rb.role_id=r.id
WHERE r.`key`='ops' AND m.web_path IN ('/log','/logSearch','/publish','/releasePipeline',
  '/releaseRun','/releaseVersion','/jenkins-build','/inspection','/inspectionDaily',
  '/inspectionWeekly','/cmdb','/transfer','/kvm','/monitor','/monitor/lobster')
ORDER BY m.web_path, b.value;
SQL
```

- 当前种子 SQL 本身含 **49 个菜单项（含目录）、207 个按钮、7 个角色**：`admin`、`public`、`super_admin`、`ops`、`readonly`、`developer`、`tester`。它们是刚导入时的参考值，不是升级后必须恢复的数字。
- `id` 为空表示菜单未建；同一路径返回多行先核对是否重复。`actual_buttons` 只作初筛，数量相同仍要对照下表链接中的权限码、API 和方法。`/transfer` 本身不注册按钮，父目录和无按钮菜单的 `button_granted` 不作判断。
- 菜单和按钮已有、仅某角色缺授权时，在「系统管理 → 角色管理」单独补授权。脚本会改动多个角色，不能用一次全量重跑代替单项修复。

## 注册功能菜单

### 新装与升级怎么选

当前 `backend/` 根目录有 **13 个注册脚本**。基础 SQL 已包含资产、堡垒机、告警、Jenkins 服务器与构建发布、AI 两页及日志采集等菜单。全新安装按下列顺序处理；升级时跳过已核对无差异的项。

1. 检查基础角色与业务按钮，尤其是日志检索筛选项。自定义角色先核对名称、key、当前角色及授权范围，再执行批量脚本。
2. 需要完整内置功能时，补文件传输、构建记录、流水线、版本记录和巡检。它们合计新增 8 个菜单项（含巡检中心目录）及 36 个按钮。加上日志筛选项，标准种子且无自定义项时参考总数为 **57 个菜单项、244 个按钮**。
3. KVM、研测运协同有独立服务并配置好代理后再注册。两者都启用时再增加 2 个入口、4 个按钮。
4. 逐个核对「角色管理」中的父目录、页面、按钮和数据范围。注册后重新登录，分别用管理员和实际业务角色验收。

### 基础模块和历史脚本

| 脚本 | 什么时候用 | 作用和注意事项 |
| --- | --- | --- |
| [register_business_buttons.py](../backend/register_business_buttons.py) | 多个业务页缺基础按钮，且接受标准角色模板 | 依赖已有业务菜单，补 `ops`、`readonly` 和管理员授权。**常规补按钮请加 `--no-rebind`**：默认会清空脚本指定账号的原角色再绑定 `ops`。即便跳过改绑，也会更新标准权限，可能给尚无当前角色的超管设默认角色。 |
| [register_log_collect.py](../backend/register_log_collect.py) | 旧环境缺「日志管理 → 采集配置」或相关动作 | 需先有日志管理目录。给所有角色菜单，管理员和运维完整操作，`readonly` 主要为查询。已有菜单时支持 `--skip-menu`。 |
| [register_aiagent.py](../backend/register_aiagent.py) | 缺模型配置、智能问答或其按钮 | 本版已有应用和路由，使用 `--skip-patch --no-rebind --with-chat`。不带 `--with-chat` 不补问答。模型配置、问答面向所有角色，护栏管理另行授权。 |
| [reg_alert_manage.py](../backend/reg_alert_manage.py) | 仅历史活跃告警入口缺失时参考 | **无预览**，需要 Django 上下文，优先按固定 ID 34 找目录，只创建菜单。先核实父目录，优先在菜单管理中补 `/alertManage`，组件 `alert/manage/index`，再单独授权。 |
| [register_jenkins.py](../backend/register_jenkins.py) | 仅历史源码接入 Jenkins 时使用 | **无预览**，修改 `settings.py` 和 `urls.py`，不会创建 Jenkins 菜单。当前源码已注册，无需运行。 |
| [register_jenkins_permission.py](../backend/register_jenkins_permission.py) | 仅确认要套用历史开发、测试权限模板时考虑 | **无预览**，会创建角色并对所有已配置 Jenkins 实例覆盖指定角色的目录前缀。`ops`、`readonly` 模板为空列表，表示所有目录。日常在 Jenkins 服务器的角色权限页面逐实例设置。 |

**只缺日志筛选项时：** 当前 SQL 已有日志检索的三个按钮，但缺 `logSearch:Facets`。在「系统管理 → 菜单管理 → 日志检索」添加按钮：名称 `主机服务筛选项`，权限标识 `logSearch:Facets`，接口 `/api/log/es/{id}/facets/`，方法 `GET`。再给需要使用筛选的角色授权。不要把 `{id}` 替换为某个数据源的实际编号。

若确实要补整套标准权限，先在测试库预览相应脚本。以下仅预览，选需要的行执行：

```bash
docker compose exec -T dvadmin3-django python register_business_buttons.py --no-rebind --dry-run
docker compose exec -T dvadmin3-django python register_log_collect.py --dry-run
docker compose exec -T dvadmin3-django python register_aiagent.py --skip-patch --no-rebind --with-chat --dry-run
```

### 增量模块及授权范围

| 脚本 | 菜单及依赖 | 写入时的行为 |
| --- | --- | --- |
| [register_transfer.py](../backend/register_transfer.py) | 资产管理 → 文件传输，依赖资产管理目录 | 默认复制「服务器管理」的菜单可见角色。加 `--no-role-copy` 仅建菜单、手动分配；实际文件操作还要有资产和凭据权限。 |
| [register_jenkins_build_record.py](../backend/register_jenkins_build_record.py) | 发布管理 → 构建记录，先迁移 `jenkins` | 全角色获得查询、详情和刷新；「到 Jenkins」依据超管关联、角色 key、名称及服务器管理写权限判定。识别到管理角色时会收回其他角色的跳转授权。首次插入可能调整同级排序。 |
| [register_release.py](../backend/register_release.py) | 发布管理 → 流水线编排、执行记录，先完成 `bastion`、`release` 迁移 | 菜单面向所有角色；管理员和运维完整操作，`readonly` 主要为 GET。其他角色按需补查询和按钮。 |
| [register_release_version.py](../backend/register_release_version.py) | 发布管理 → 版本记录，先迁移 `release` | 管理员和运维可读写，其余角色只读。重跑会删除这些只读角色已有的非 GET 授权，先核对自定义例外。 |
| [register_inspection.py](../backend/register_inspection.py) | 新增巡检中心、巡检日报和巡检周报 | 默认管理员、运维及只读角色可用。可用 `--roles admin,ops` 指定完整授权对象，`readonly` 仍可查看和导出。 |
| [register_kvm.py](../backend/register_kvm.py) | 资产管理 → KVM 管理 | 默认复制服务器管理可见角色并授予跳转、诊断。目标使用共享管理账号，建议明确指定 `--roles`。 |
| [register_lobster.py](../backend/register_lobster.py) | 监控告警 → 龙虾系统监控 | 默认面向所有角色，建议指定 `--roles`。`--clean-legacy` 会删除旧目录和子菜单，常规升级不要附带。 |

**执行前确认角色匹配。** 部分脚本会按名称包含“管理员”“运维”或超管关联角色来判定管理权限。流水线、版本记录、日志采集、默认巡检在找不到管理员和 `ops` 时可能给全部角色完整权限。若使用自定义角色体系，先在副本验证。`--roles` 限制本次授予的对象，不保证撤销旧授权。部分脚本会覆盖原授权的数据范围。

### 集中预览与逐项执行

新装可一次预览 5 个内置增量模块。下面的函数只允许显式列出的脚本，在同一个 Bash 终端中执行。已有环境从列表中删去不需要的行。预览并非完整的权限差异报告：有的脚本在授权前就退出，有的找不到 Django 环境会打印“跳过”。检查输出里的跳过、警告和未找到项。

```bash
preview_modules() {
  local script
  for script in register_transfer.py register_jenkins_build_record.py \
                register_release.py register_release_version.py register_inspection.py
  do
    echo "预览 $script"
    docker compose exec -T dvadmin3-django python "$script" --dry-run || return 1
  done
}
preview_modules
```

核对通过后按需逐行执行，每行结束先检查输出。正式执行可能更新已有菜单或回收旧授权。脚本部分成功时先复查数据库，再决定从哪一步继续。

```bash
docker compose exec -T dvadmin3-django python register_transfer.py
docker compose exec -T dvadmin3-django python register_jenkins_build_record.py
docker compose exec -T dvadmin3-django python register_release.py
docker compose exec -T dvadmin3-django python register_release_version.py
docker compose exec -T dvadmin3-django python register_inspection.py
```

流水线、版本记录、构建记录、巡检和日志采集支持 `--skip-menu`，仅在相应子菜单已经存在、需要保留现有菜单配置时使用；仍会处理按钮和授权。外部集成单独预览，示例只授予 `admin`，实际按现场替换，确认后仅去掉 `--dry-run`：

```bash
docker compose exec -T dvadmin3-django python register_kvm.py --roles admin --dry-run
docker compose exec -T dvadmin3-django python register_lobster.py --roles admin --dry-run
```

## 启动与检查

以下步骤供首次安装和升级共用。先检查数据库和应用，再启动任务调度与 Web。若需在界面手动补按钮，主站启动后先由管理员配置，再开放给业务用户。

```bash
docker compose exec -T dvadmin3-django python manage.py migrate --check
docker compose exec -T dvadmin3-django python manage.py security_preflight
docker compose up -d --no-deps dvadmin3-celery dvadmin3-web
docker compose exec -T dvadmin3-web nginx -t
docker compose ps
docker compose logs --tail=60 dvadmin3-django dvadmin3-celery dvadmin3-web
curl -fsS http://127.0.0.1:8080/devops/healthz
curl -fsS http://127.0.0.1:8080/devops/readiness
```

预期五个服务均在运行，两个请求分别返回 `OK`。`healthz` 说明请求到了 Django，`readiness` 会查询数据库，不能替代 Redis 或 Celery 测试。`security_preflight` 检查配置、部分表字段、路由及依赖，不检查全量菜单、发布表或外部数据源连通性。

首次安装访问 `http://<服务器IP>:8080`，初始账号 `superadmin`，密码 `admin123456`。首次登录立即修改密码，核对初始化创建的 `admin`、`test` 等账号，停用不需要的账号。确认管理员当前角色已选定，并用普通角色重新登录检查授权。

## 模块接入

按实际使用的场景执行。Compose 不会替你部署 Jenkins、Prometheus、Alertmanager、Grafana、Elasticsearch 或两个外部管理系统。先确认 **Django 容器**能访问服务端地址；浏览器内嵌或跳转的地址还要能从用户电脑访问。

| 模块 | 配置顺序 | 最小验收 |
| --- | --- | --- |
| CMDB、堡垒机、文件传输 | 建机房、环境和业务线 → 导入测试服务器 → 设置资产授权 → 添加凭据并分配可见范围 | 用授权账号登录一台测试机、退出并核对会话记录；在测试目录传输样例文件，检查传输结果。 |
| Jenkins | 添加服务器、访问地址和凭据 → 检查连接 → 按实例给角色配置 Job 目录前缀 → 检查构建按钮 | 分别用开发和运维角色核对可见目录；在测试 Job 发起一次构建，核对构建记录中的触发人、编号与结果。 |
| 流水线、版本记录 | 先配目标资产、凭据和需要的 Jenkins Job，再编排检查、构建、上传、命令或通知节点。按版本号、环境、实验室维护版本明细 | 先做节点预检，再在测试环境推进一次，核对执行记录和逐台结果。当前自动执行由页面驱动，执行期间不要刷新或关闭页面。 |
| 监控、告警 | 添加 Prometheus 和 Alertmanager 数据源 → 验证指标 → 配置规则、通知渠道、群组和模板 → 接通下方 Webhook。Grafana 大屏单独配置 | 选一条测试告警，核对活跃状态、历史事件、恢复时间和测试渠道收件情况。 |
| 巡检中心 | 先确认平台已有历史告警，监控数据源可用；选择有记录的日期或周 | 对照告警统计，分别导出 Word 和 Excel，检查日期、节点、未恢复数量。 |
| 日志 | 配置 ES 数据源 → 核对索引、时间字段和查询区间 → 若需采集，再为测试机配置 Filebeat 及采集路径 | 查询已知日志，核对主机和服务筛选项；采集下发前先验证目标路径和输出目的地。 |
| AI 运维助手 | 管理员确认工具及使用范围，使用者在模型配置中添加自己的提供方、地址和模型，测试连接后设为默认 | 先验证普通问答，再用已授权的测试资产验证查询。 |
| 定时任务 | 确认 `dvadmin3-celery` 正常启动，检查任务管理和任务日志 | 观察一次已知任务的调度与完成时间；同一套任务不要重复启动 beat。 |

`python manage.py init_cmdb` 会创建示例环境、业务线和机房，`python manage.py init_monitor` 会创建占位数据源。两者在 Django 容器内按需执行，生产环境可直接录入现场数据。系统目录下的 `0002_fill_menu_i18n.sql` 和 `0004_fill_menubutton_i18n.sql` 是独立翻译补丁，不属于常规 `migrate` 或功能注册流程。

### Alertmanager 回调

参考 [Prometheus 示例](../docker_env/prometheus/)和 [Alertmanager 示例](../docker_env/alertmanager/)。示例中的地址需按实际网络替换。经主站代理时，接收地址为 `http://<平台主机>:8080/api/alert/webhook/receiver/`；若前置网关提供 HTTPS，则使用对应外部地址。Nginx 会剥离 `/api`，Django 实际路由是 `/alert/webhook/receiver/`。不要把带 `/api` 的地址直接指向 Django 端口。

在 Alertmanager 对应 `webhook_configs` 中将 `http_config.authorization.credentials` 设置为平台的 `ALERT_WEBHOOK_SECRET`，认证类型为 `Bearer`。修改之后分别在两端确认配置生效。能看到活跃告警但没有历史记录时，先查回调是否送达和认证是否成功。

### 研测运协同与 KVM

| 检查位置 | 研测运协同 | KVM 管理 |
| --- | --- | --- |
| `.env` 后端访问参数 | `LOBSTER_BASE_URL`、`LOBSTER_SSO_MODE`，按对方要求配置共享密钥、登录页和目标路径 | `KVM_BASE_URL`、`KVM_USERNAME`、`KVM_PASSWORD`、`KVM_TARGET_PATH` |
| 浏览器跳转 | `LOBSTER_PORTAL_BASE` / `LOBSTER_PORTAL_PORT`，默认 `8081` | `KVM_PORTAL_BASE` / `KVM_PORTAL_PORT`，默认 `8082` |
| Nginx 对应站点 | `8081` 的 `proxy_pass`、`Host` 和 `/lobster-login` | `8082` 的 `proxy_pass`、`Host` 和 `/kvm-login` |

**修改 `.env` 不会改写 Nginx。** 当前 KVM 模板与 Nginx 的示例地址不同，必须分别核对后端和代理访问的目标。若调整外部端口，同时检查 Compose 映射、Nginx 监听端口和浏览器使用的入口。修改后重新创建受影响的容器，检查 Nginx 配置并重新加载。用指定角色确认能打开目标页面，再用无授权角色检查菜单范围。

## 验收与排障

| 现象 | 检查顺序 |
| --- | --- |
| 服务运行但首页 502 | 核对 Django 日志、`127.0.0.1:8000/healthz` 和经 Nginx 的 `/devops/healthz`；若只有代理失败，检查固定 IP、代理目标及容器网络。 |
| 预检提示 `ALLOWED_HOSTS` 或访问返回 400 | 将实际域名或 IP 写入 `env.py`，去掉 `*`，重启应用。域名不带协议和端口。 |
| 新功能菜单完全没有 | 查询 `web_path` → 父目录与子菜单是否启用、可见 → 当前角色是否获授权 → 重新登录。只跑迁移不会新增菜单。 |
| 打开菜单后白屏或找不到组件 | 对照菜单 `component` 与 `web/src/views/` 文件，核实前端镜像来自本次提交。仅重启 Django 不会更新前端。 |
| 页面有入口，但列表为空或 HTTP 200、业务码 4000 | 先看响应消息；若提示权限不足，对照按钮权限码、API 模板、请求方法与当前角色的授权。查询成功却无数据再查资产范围、Job 前缀、索引和时间条件。 |
| 脚本打印跳过、父目录不存在或角色未匹配 | 确认在 Django 容器 `/backend` 执行，检查应用配置、迁移、现有目录名与角色 key。先处理前置条件，不能只看退出码。 |
| 旧凭据突然不可用 | 核对原 `CREDENTIAL_ENCRYPTION_KEY` 和配置挂载，先运行只检查模式的 `migrate_secrets`。不要用新密钥覆盖历史密文。 |
| 告警或后台任务不更新 | 分别查看回调记录、Redis 连接、Celery 启动日志和任务记录。仅 `readiness` 返回成功不足以确认任务链路正常。 |

每次上线记录：原提交、目标提交、备份位置、实际执行的迁移与注册脚本（含参数）、人工授权变更、验收账号所属角色及结果。下次升级以当前库查询结果为准。

## 回退

1. 验收失败时先停止开放新版本，保存本次日志和实际执行到的步骤，确认是否已经产生业务写入。若只有单个角色授权不符，优先按升级前记录恢复该角色。
2. **仅代码或镜像变更**：确认旧代码兼容当前数据库后，恢复 `revision.txt` 记录的版本、旧配置和对应镜像，或用旧源码重建。后端是源码挂载，只换镜像不能回退 Python 代码。
3. **执行过迁移、批量授权或密钥迁移**：先保留故障现场的数据库副本。将备份 `database.sql` 恢复到独立空库，配套使用备份的 `env.py`、`.env`、代理配置和必要的媒体文件，验证后再切换。若升级后已有新数据，先确认增量保留方案，避免直接覆盖。不要用种子 SQL、`--fake` 或删除数据目录来回退。
4. 按[启动与检查](#启动与检查)复验，核对用户角色、原有凭据、历史记录及关键任务后再恢复流量。
