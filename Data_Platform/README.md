# 数据中台

为财经情报平台管理信息源、调用授权数据接口、保存内容及版本，并通过 API 和事件提供给知识与社区和智能体模块。

当前已验收 **14 / 26 项**。进度 53.8%。020 文本加工已通过真实模型及异步验收，媒体处理单列。按用户确认只实施 Data Platform，021–025 的跨项目部分保留待验。

| 要查什么 | 入口 |
| --- | --- |
| 按编号查进度与验收证据 | [实施计划](docs/01-数据中台0.1实施计划与进度.md) |
| 需求与边界 | [V0.1 需求](docs/数据中台0.1需求文档.md) |
| 首批账号 | [四平台结构化清单](docs/初始关注文档.json) |
| 环境版本与启动条件 | [环境盘点](docs/001-环境盘点.md) |
| 本地模型与摘要 | [配置、队列和实际推理记录](docs/020-本地内容加工.md) |
| 创建备份与隔离恢复 | [脚本和双盘演练](docs/019-备份恢复演练.md) |
| 对象存储、保留、导出和删除 | [操作与实测](docs/018-分层存储验收.md) |
| 人工来源同步、正文与版本 | [调用与本地验收](docs/014-本地内容入库.md) |
| 信息源管理页面及批量导入 | [本机工作台](http://127.0.0.1:18761/ui/) · [使用说明](docs/013-信息源工作台.md) |
| 创建本机成员与管理信息源 | [身份及 API 示例](docs/012-信息源权限.md) |
| 本地正文、X 时间线文件、Provider 启停与配额 | [运维命令与验收](docs/011-本地Provider.md) |
| 数据库结构与迁移 | [数据库目录](database/README.md) |
| 开发、文件与提交约定 | [维护规范](AGENTS.md) |

## 本地启动

从 Data_Platform 目录执行以下 PowerShell 命令。初次启动需要 Docker、Compose 及可访问的镜像和 Python 包源。

```powershell
./scripts/init-local.ps1
docker compose build api
docker compose up -d --wait
./scripts/check-foundation.ps1
```

API 仅监听本机，默认健康检查为 [GET /health](http://127.0.0.1:18761/health)。数据库仅在 Compose 网络内开放，密码在被 Git 忽略的本地 .env 中。使用 docker compose down 停止服务并保留命名卷。
