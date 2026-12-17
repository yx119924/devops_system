# XwOps · DevOps 运维平台

XwOps 是一套可自建的运维平台。值班人员可以查看告警、检索日志、连接主机排障，发布时可以把 Jenkins 构建和多台服务器上的部署步骤编排成一条流水线。

[部署与升级指南](docs/deployment.md) · [主要功能](#主要功能) · [界面预览](#界面预览)

![运维首页：服务器在线率、活跃告警、在线会话和最近 7 天告警趋势](docs/images/home.png)

## 主要功能

| 场景 | 功能 |
| --- | --- |
| 资产与远程运维 | 按机房、环境和业务线管理服务器，批量导入资产；通过 Web SSH 登录、批量下发命令，使用 SFTP 传输文件，支持分片上传和断点续传。 |
| 构建与发布 | 按角色授权 Jenkins 目录，追踪手动和流水线触发的构建；编排环境检查、构建、制品上传、命令和通知，支持重跑失败节点。按环境和实验室维护版本记录。 |
| 监控与告警 | 查询 Prometheus 指标，查看 Grafana 看板；管理告警规则、活跃告警和历史事件，通过邮件、企业微信或飞书通知值班人员。 |
| 日志与巡检 | 下发 Filebeat 采集配置，按主机、服务和关键字检索日志；生成巡检日报、周报，导出 Word 报告和 Excel 附表。 |
| 权限与审计 | 按角色分配菜单、按钮和凭据访问权限，回放 SSH 会话，查询命令和操作记录。 |
| AI 运维助手 | 接入自选模型，用自然语言查询资产，在授权范围内调用诊断工具。 |

还可按需接入 KVM 管理系统和研测运协同平台。

## 界面预览

| 流水线编排 · 配置 Jenkins 构建参数 | 巡检日报 · 查看告警类别与高峰时段 |
| :---: | :---: |
| [![订单服务预发布流水线](docs/images/pipeline.png)](docs/images/pipeline.png) | [![巡检日报与告警分布](docs/images/inspection.png)](docs/images/inspection.png) |

截图均使用演示数据，点击可查看原图。

## 部署

使用 Docker Compose 从源码构建 Vue 3 前端和 Django 后端，同时启动 Nginx、Celery、MySQL 和 Redis。Jenkins、监控和日志服务按需接入。

首次安装请按[部署指南](docs/deployment.md)配置密钥、初始化数据库并注册所需菜单。已有环境请直接查看[升级步骤](docs/deployment.md#升级)。

基于 DVAdmin3 二次开发，采用 [Apache License 2.0](LICENSE)。上游声明见 [NOTICE](NOTICE)。
