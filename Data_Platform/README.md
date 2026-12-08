# 数据中台

为财经情报平台管理信息源、调用授权数据接口、保存内容及版本，并通过 API 和事件提供给知识与社区和智能体模块。

当前已验收 **16 / 26 项**。进度 61.5%。011、014–017 待真实 Provider，021、023–025 待跨项目联调，026 待联合验收。027 单列后续评估。

| 要查什么 | 入口 |
| --- | --- |
| 按编号查进度与验收证据 | [实施计划](docs/01-数据中台0.1实施计划与进度.md) |
| 需求与边界 | [V0.1 需求](docs/数据中台0.1需求文档.md) |
| 首批账号 | [四平台结构化清单](docs/初始关注文档.json) |
| 数据库结构与迁移 | [字段、主外键与索引](database/表字段索引.md) · [迁移目录](database/README.md) |
| 开发、文件与提交约定 | [维护规范](AGENTS.md) · [运行格式和进度检查](scripts/check-project.ps1) |
| 环境版本与启动条件 | [环境盘点](docs/001-环境盘点.md) |
| 四平台获准文件、Provider 配额与调用费用对账 | [导入接口、账单确认及运维命令](docs/011-本地Provider.md) |
| 创建本机成员与管理信息源 | [身份及 API 示例](docs/012-信息源权限.md) |
| 信息源管理页面及批量导入 | [本机工作台](http://127.0.0.1:18761/ui/) · [使用说明](docs/013-信息源工作台.md) |
| 人工来源同步、断点续跑与补采时间窗 | [调用与本地验收](docs/014-本地内容入库.md) |
| 对象存储、保留、导出和删除 | [操作与实测](docs/018-分层存储验收.md) |
| 创建备份与隔离恢复 | [脚本和双盘演练](docs/019-备份恢复演练.md) |
| 本地模型与摘要 | [配置、队列和实际推理记录](docs/020-本地内容加工.md) |
| 阅读、选区定位与事件游标 | [中台接口与跨项目验收项](docs/021-阅读定位与事件.md) |
| 按需生成和播放中文或英语语音 | [TTS 接口与本地播放验收](docs/022-按需朗读.md) |
| 主动引用、撤回与社区交接 | [引用契约与 024 联调条件](docs/023-引用与社区交接.md) |
| Agent 使用中台检索、原文与摘要 | [身份、引用、审计与索引健康](docs/025-Agent数据接口.md) |
| 026 本地验收与待联调场景 | [需求第 18 节验收清单和复测命令](docs/026-本地验收与联调清单.md) |

## 第一次使用

1. 打开[本机工作台](http://127.0.0.1:18761/ui/)。已有成员令牌可直接登录。首次创建自己的管理员身份时，在 Data_Platform 目录执行下面的命令，将组织和姓名替换为自己的值。此命令每执行一次都会创建一名成员，请保存首次生成的令牌。

   ```powershell
   $key = docker compose run --rm --no-deps -T migrate python -m app.identity --org "我的企业" --name "我的姓名" --role admin
   $key.Trim() | Set-Clipboard
   ```

2. 把令牌粘贴到“本机成员令牌”，点“进入工作台”。在“批量导入”选择 [初始关注文档.json](docs/初始关注文档.json)，选“个人”或“企业公共”，先“预览文件”，核对后“确认导入有效行”。同一个管理员身份可维护这两种来源。归属按本次导入选择。
3. 要读到第一篇文章，打开 [FastAPI 交互文档](http://127.0.0.1:18761/docs)，点 Authorize 并粘贴令牌本身。先在 GET /v1/sources 点 Try it out → Execute，找到目标来源的 id 和 platform。再执行 POST /v1/sources/{source_id}/inputs，路径填该 id。下面是请求体示例，operation_id 可在 PowerShell 用 `[guid]::NewGuid()` 生成，platform 与所选来源保持一致。

   ```json
   {
     "operation_id": "换成新生成的 UUID",
     "document": {
       "source_ref": "换成同一个来源 id",
       "platform": "x",
       "title": "我的第一篇资料",
       "body_text": "这里填写自己有权保存的正文。",
       "retention_basis": "本人创作"
     }
   }
   ```

4. 回工作台点该来源的“本地同步”，然后在交互文档执行 GET /v1/contents。取返回条目的 id，执行 GET /v1/contents/{content_id} 阅读正文。工作台的“任务历史”可查看这次同步的结果。当前使用本地输入；真实平台自动采集待 Provider 准入。
5. 需要摘要或朗读时，先给来源配置对应的 summary 或 audio 保存授权，再按内容 id 和版本调用处理接口。[本地摘要](docs/020-本地内容加工.md) · [按需朗读](docs/022-按需朗读.md)

## 本地启动

从 Data_Platform 目录执行以下 PowerShell 命令。初次启动需要 Docker、Compose 及可访问的镜像和 Python 包源。

```powershell
./scripts/init-local.ps1
docker compose build api
docker compose up -d --wait
./scripts/check-foundation.ps1
```

API 仅监听本机，默认健康检查为 [GET /health](http://127.0.0.1:18761/health)。数据库仅在 Compose 网络内开放，密码在被 Git 忽略的本地 .env 中。使用 docker compose down 停止服务并保留命名卷。

## 用代码回填 X 公开收录页

从项目目录执行下面命令。脚本从初始关注文档读取 X 用户名，以普通 HTTP 请求检查 XOutlier 和 OffMedian 的公开页面，按作者和帖子 ID 提取页面展示的文字。采集过程使用 Python 标准库，无需模型、令牌或 X API。

```powershell
docker compose run --rm --no-deps -T -v "${PWD}:/workspace" -w /workspace api python scripts/collect_x_history.py
```

结果保存在 `.local/x-history/<用户名>.json`，全清单汇总在 `.local/x-history/summary.json`。可在命令末尾加 `--handle openAI` 单独更新账号，或加 `--resume` 续跑失败或中断的页面。每个账号按原帖 ID 合并观测并保留各收录页的链接和文本，文本可能是节选。脚本只跟随同一账号页面公开标注的下一页。收录范围和停止原因见[004 接入可行性](docs/004-接入可行性.md)。结果保存在本地文件，生产内容库继续使用获准导入流程。

完成索引回填后，执行以下命令逐条核对没有索引正文的帖子。默认跳过已经确认的附件；加 `--all-posts` 可同时检查带文字的帖子。每条记录保留详情来源、图片地址、视频播放地址和封面。作者不一致的记录单列待核实。

```powershell
docker compose run --rm --no-deps -T -v "${PWD}:/workspace" -w /workspace api python -m scripts.collect_x_media
```

默认核对报告在 `.local/x-history/media-no-text.json`。此步骤保存媒体引用。归档文件时，先将帖子作为有权留存的内容导入，在相应来源和版本下通过[对象存储流程](docs/018-分层存储验收.md)登记附件。PostgreSQL 保存内容与对象的关联，RustFS 保存获准上传的文件。

## 增量测试

按改动选择实施编号。例如预算调整用 `./scripts/check-local.ps1 -Feature 011 -Case budget`，划线定位用 `./scripts/check-local.ps1 -Feature 021`。添加 `-Preview` 可先查看用例。同一提交涉及多个功能时可指定多个相关编号。[用例选择与依赖](docs/026-本地验收与联调清单.md)

## 维护检查

在开发用 Python 环境中安装 Ruff。规范检查默认只扫描本次新增或改动的 Python 文件，也可用 -PythonFile 指定受影响的文件。数据库迁移变更时再核对字段索引。

```powershell
python -m pip install ruff==0.11.13
./scripts/check-project.ps1
./scripts/export-schema.ps1 -Check
```
