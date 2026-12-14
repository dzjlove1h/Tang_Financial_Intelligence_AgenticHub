# 数据中台

为财经情报平台管理信息源、调用授权数据接口、保存内容及版本，并通过 API 和事件提供给知识与社区和智能体模块。

当前已验收 **19 / 26 项**。进度 73.1%。011、014–017 待真实采集与费用核验，026 待联合验收。025 已移出本期，027 单列评估。

[016 公众号长短链接核验](docs/016-任务恢复.md#公众号长短链接核验) · [定向恢复验收](docs/026-本地验收与联调清单.md#016-公众号长短链接核验)　V1 可用本机微信卡片和归档交叉核验同一篇文章。确认后沿用原内容 ID，已有完整图文优先。

[016 全关注采集批次](docs/016-任务恢复.md#全关注采集批次) · [请求、进度与重试](docs/008-数据中台API接口手册.md#全关注采集批次) · [隔离验收](docs/026-本地验收与联调清单.md#016-全关注采集批次)　应用迁移 044 后在 Windows 主机运行 `.\.venv\Scripts\python.exe -m scripts.run_collection_batches`。调用 `POST /v1/collectors/{platform}/batches`，按平台遍历当前成员关注，每个来源只取最新一项。

[020 三平台实时验收](docs/026-实时摘要三平台验收.md) · [验收流程图](docs/026-实时摘要三平台验收.svg)　小红书 20 张原图与抖音既有视频记录各生成一次。[X 复验](docs/026-实时摘要三平台验收.md#x-单篇复验)通过。[新版阅读页](http://127.0.0.1:4184/#/a/ba0699a5-c58b-4a75-906d-fae6f86e8ef9/v/1)点「AI 摘要」再选「仅本次生成」。4 张原图给 DeepSeek，18 秒静音画面给 GLM。结果不保存。

[020 实时摘要与朗读](docs/020-实时摘要与朗读.md) · [流程图](docs/020-实时摘要与朗读.svg) · [增量验收](docs/026-本地验收与联调清单.md#020-实时摘要)　移动阅读点按后生成。DeepSeek Flash 处理正文与获准的原图。视频优先复用已有结果，必要时由 GLM 分析获授权的静音片段。本机 Qwen 使用本次摘要朗读，不保存摘要与音频。仅手动点按可触发模型。

[020 手动多模态分析](docs/020-多模态手动分析与验收.md) · [流程图](docs/020-多模态手动分析流程.svg)　G1–G8 手动多模态分析已验 8/8（100%）。全量回归通过后端 209 项、阅读端 159 项。四平台核对 8 个版本，6 个可读取，2 个 X 版本因用途限制拒绝。仅 3 次手动云端请求。常驻付费和自动调用均关闭，困难语音与财经精度仍待验。见[联合验收](docs/026-手动多模态四平台联合验收.md)和[验收流程图](docs/026-手动多模态四平台联合验收.svg)。

[本期剩余 6 项及所需证据](docs/026-本地验收与联调清单.md#本期剩余工作) · [新增关注四平台专项](docs/026-新增关注四平台验收矩阵.md)

| 要查什么 | 入口 |
| --- | --- |
| 按编号查进度与验收证据 | [实施计划](docs/01-数据中台0.1实施计划与进度.md) |
| 015.10 财联社话题映射预览 | [775 个话题的可对应、待复核及未对应清单](docs/026-财联社话题映射预览.md) · [逐条理由](docs/026-财联社话题映射预览.json) |
| 015.9 快讯分类目录 | [金十 21 项与财联社 35 个栏目对照](docs/026-快讯原生分类对照.md) · [原生目录快照](docs/026-快讯原生分类目录.json) · [045 已落库](database/015-财经快讯.md#原生分类目录) |
| 015.8 快讯原生分类 | [财联社话题与金十分类实测](docs/026-快讯原生分类研究.md) · [只读复核与离线用例](tests/check_flash_native_labels.py) |
| 015.7 财经电报双端接入 | [客户端底栏阅读提示词](docs/021-客户端财经电报接入提示词.md) · [PC 采集管理提示词](docs/021-PC财经电报接入提示词.md) · [接口分工](docs/008-财经快讯API.md#接入区域) · [代理核验](docs/026-本地验收与联调清单.md#0157-客户端阅读与-pc-采集管理) |
| 015.5 金十原文链接 | [菜单与详情核对、同秒修订及实验结果](docs/026-金十原文链接研究.md) · [研究探针与离线测试](tests/check_jin10_menu.py) |
| 015.4 快讯五字段 | [架构图](docs/015-快讯五字段管道.svg) · [阅读字段、持久化与金十补链设计](docs/015-快讯五字段管道设计.md) · [读取模型](app/flash/reading.py) · [验收](docs/026-本地验收与联调清单.md#0154-快讯五字段) |
| 015.3 页面与采集延迟 | [财联社 23 秒定位、金十修订与一小时对照](docs/026-财经快讯上游延迟.md) · [逐条计时](docs/026-财经快讯一小时实测.csv) |
| 015.2 快讯常驻部署 | [六平台运营台](http://127.0.0.1:4178/#/overview) · [财联社](http://127.0.0.1:4178/#/sources?platform=cls) · [金十数据](http://127.0.0.1:4178/#/sources?platform=jin10) · [备份、迁移、延迟分析与持续实测](docs/026-财经快讯上线验收.md) |
| 015.1 财联社与金十实时快讯 | [架构、接入与运维](docs/015-财经快讯管道.md) · [REST 与 SSE](docs/008-财经快讯API.md) · [表与索引](database/015-财经快讯.md) · [实测](docs/026-财经快讯验收.md) · [双端提示词](docs/021-财经快讯接入提示词.md) |
| 013.12 微信桌面选号 | [操作、实测与启用方式](docs/013-微信桌面选号与采集.md) · [桌面进程](scripts/run_wechat_desktop.py) · [四平台 60/64](docs/026-新增关注四平台验收矩阵.md)。本人明确允许占用微信时，手动搜索、选号刷新后自动首采 |
| 013.11 微信原版搜索 | [过期资料刷新与最新头条实测](docs/013-公众号原版搜索刷新实测.md) · [单次手动入口](scripts/refresh_wechat_once.py) |
| 013.10 微信多入口 | [本机全名、原始 ID 及头条链接去重](docs/013-公众号多入口去重.md) · [专项矩阵](docs/026-新增关注四平台验收矩阵.md) |
| 013.9 抖音仅手动 | [公开作品免登录实测、故障提示及手动恢复](docs/013-抖音免登录手动获取.md) · [四项待办](docs/013-抖音新增关注待办.md) · [专项矩阵](docs/026-新增关注四平台验收矩阵.md) |
| 013.8 X 昵称搜索 | [查找候选、核对账号与工作台实采](docs/013-X用户搜索.md) · [专项矩阵](docs/026-新增关注四平台验收矩阵.md) |
| 013.7 X 本机会话与抖音免登录手动获取 | [正式 Chrome、身份核对与媒体实测](docs/013-双平台身份与采集.md) · [专项 51/64](docs/026-新增关注四平台验收矩阵.md) |
| 013.6 X 和抖音本机登录入口 | [成员授权、启动方式和未登录验收](docs/013-X与抖音本机登录.md) · 仅显式登录打开窗口，抖音仍按次获取 |
| 013.5 公众号缓存与后台接续 | [运行方式、真实文章及回放范围](docs/013-公众号后台接续.md) · [专项验收 47/64](docs/026-新增关注四平台验收矩阵.md) |
| 013.4 小红书搜索与首采 | [本机登录、个人关注及图集视频验证](docs/013-小红书登录与实采.md) · [接口](docs/008-数据中台API接口手册.md#0134-小红书外部搜索与首采) · [专项验收 46/64](docs/026-新增关注四平台验收矩阵.md) |
| 013.3 本机浏览器读取 | [抖音指定作品、小红书扫码入口与 X 回归](docs/013-新增关注第二轮实施.md#0133-本机浏览器读取) · [启用及接口](docs/008-数据中台API接口手册.md#0133-抖音按次读取与小红书本机登录) |
| 013.2 新增关注第二轮 | [公众号刷新后首采、复采和本地订阅](docs/013-新增关注第二轮实施.md) · [验收矩阵](docs/026-新增关注四平台验收矩阵.md) |
| 013.1 新增关注首轮实施 | [工作台、启用条件和隔离验证](docs/013-新增关注首轮实施.md) · [本轮 HTTP 证据](docs/013-新增关注首轮HTTP证据.csv) · [接口手册](docs/008-数据中台API接口手册.md#0131-本地关注) |
| 新增关注、账号核实与首采（研究） | [四平台实测与统一接口建议](docs/013-新增关注专项研究.md) · [身份与订阅设计](database/013-关注身份与订阅设计.md) · [HTTP 证据](docs/013-新增关注HTTP实测.csv) · [X 索引对照](docs/013-X索引比对.csv) |
| 新增关注功能设计与放行条件 | [页面、接口及四平台采集方式](docs/013-新增关注功能设计.md) · [四平台 64 项验收矩阵](docs/026-新增关注四平台验收矩阵.md) |
| 012.1 登录、成员与企业来源 | [成员入口](http://localhost:4180/) · [架构图](docs/012-成员访问架构.svg) · [使用与迁移手册](docs/012-成员登录与企业迁移.md) · [身份 ER 图](database/012-成员身份与来源归属.md) |
| 个人划线、笔记、收藏夹与跨端恢复 | [成员站点](http://localhost:4180/) · [架构图](docs/021-私人知识架构.svg) · [使用、接口与部署](docs/021-私人知识实施手册.md) · [ER 图与字段](database/knowledge/README.md) · [真实验收](docs/026-本地验收与联调清单.md#021-私人知识与跨端恢复) |
| 023 文章评论、划线分享、站内转发和观点引用 | [观点广场](http://localhost:4180/#/plaza) · [运行架构与撤回范围](docs/023-观点广场与引用架构.svg) · [成员操作、管理员按来源开通与接口](docs/023-观点广场实施手册.md) · [ER 图](database/knowledge/023-企业讨论数据字典.md) · [实测记录](docs/026-本地验收与联调清单.md#023-观点广场与引用) |
| 024 互动、消息、跨端续读与个人检索 | [个人知识库](http://localhost:4180/#/me) · [架构图](docs/024-互动与个人知识架构.svg) · [双端接口、权限和部署](docs/024-互动与个人知识实施手册.md) · [ER 图与约束](database/knowledge/024-互动与阅读数据字典.md) · [实测记录](docs/026-本地验收与联调清单.md#024-互动消息与个人知识) |
| 024 企业群组与撤权 | [操作与接口](docs/024-企业群组实施手册.md) · [架构图](docs/024-企业群组权限架构.svg) · [ER 图与约束](database/knowledge/024-企业群组数据设计.md) · [组外搜索、跨端撤权及回归验收](docs/026-本地验收与联调清单.md#024-企业群组验收) |
| 后续文章互动 | [业务方案](docs/021-统一登录与知识社区方案.md) · [数据设计](database/021-身份与知识社区数据设计.md) · [双端接口与验收计划](docs/021-双端接口与联调设计.md) |
| 需求与边界 | [V0.1 需求](docs/数据中台0.1需求文档.md) |
| 初始关注清单 | [四平台结构化清单，含 57 个公众号](docs/初始关注文档.json) |
| 数据库结构与迁移 | [字段、主外键与索引](database/表字段索引.md) · [迁移目录](database/README.md) |
| 开发、文件与提交约定 | [维护规范](AGENTS.md) · [运行格式和进度检查](scripts/check-project.ps1) |
| 环境版本与启动条件 | [环境盘点](docs/001-环境盘点.md) |
| 四平台获准文件、按天和按月控制费用 | [导入、调用配额、金额预算与账单确认](docs/011-本地Provider.md) |
| 创建本机成员、管理信息源、读取订阅来源最新内容 | [身份及 API 示例](docs/012-信息源权限.md) |
| 全部 HTTP 接口、采集任务、异常与摘要 | [API 接口手册](docs/008-数据中台API接口手册.md) |
| 首页信息流、正文与摘要预览、引用状态 | [信息流字段](docs/008-数据中台API接口手册.md#内容摘要与阅读) |
| 从信息流、详情或来源清单打开四个平台的原文 | [原文链接字段](docs/008-数据中台API接口手册.md#原文链接) · [跳转验收](docs/026-本地验收与联调清单.md#008-四平台原文链接) |
| 封面、图文穿插、历史版本与视频 | [新版文章查询接口](docs/008-数据中台API接口手册.md#内容摘要与阅读) · [前端改造提示词](docs/008-文章阅读前端接入提示词.md) |
| 补录公众号原文及历史图片尺寸 | [单篇补录](docs/015-本地增量与对账.md#阅读补录) · [归档配图](docs/018-分层存储验收.md#文章阅读结构) · [验收记录](docs/026-本地验收与联调清单.md#按改动复测) |
| 信息源管理页面及批量导入 | [本机工作台](http://127.0.0.1:18761/ui/) · [使用说明](docs/013-信息源工作台.md) |
| 人工来源同步、断点续跑与补采时间窗 | [调用与本地验收](docs/014-本地内容入库.md) |
| 对象存储、保留、导出和删除 | [操作与实测](docs/018-分层存储验收.md) |
| 创建备份与隔离恢复 | [脚本和双盘演练](docs/019-备份恢复演练.md) |
| 版本摘要、图片和视频转写 | [DeepSeek 摘要配置与处理链路](docs/020-本地内容加工.md#deepseek-版本摘要) |
| 020 本地媒体处理 | [已移除 Tesseract](docs/020-本地内容加工.md#移除本地-ocr) · 旧图文证据按授权保留。视频可用文字字幕与本地 ASR，不自动切换云端 |
| 026 真实媒体对照 | [两张原图与 18 秒短片](docs/026-多模态模型对照验收.md) · [流程图](docs/026-多模态模型对照流程.svg) · DeepSeek Flash 读图表现较好，GLM 识别画面和字幕但未取得口播，保留本地 ASR |
| 026 多模态摘要专项 | [全量测试、8 个真实版本与复测命令](docs/026-多模态摘要全量测试与联合验收.md) · [验收流程图](docs/026-多模态联合验收流程.svg) · 财经数字质量未达标，保留手动模式 |
| 多模态摘要（020 A–F） | [当前流程图](docs/020-版本摘要与本地证据流程.svg) · [总体流程图](docs/020-多模态摘要处理流程.svg) · [配置与运行](docs/020-本地内容加工.md#b-的配置和部署边界) · [技术方案](docs/020-多模态摘要技术方案.md) · [数据设计](database/020-多模态证据与摘要数据设计.md) |
| 020 双端摘要 | [E 阶段实施与验收](docs/020-双端摘要与朗读验收.md) · [双端流程](docs/020-双端摘要与朗读流程.svg) · 4/4，仅模拟上游 |
| 证据检索分项记录 | [实施与增量验收](docs/025-多模态证据检索与验收.md) · [检索流程](docs/025-多模态证据检索流程.svg) · 4/4，默认关闭 |
| 020 融合摘要 | [D 阶段实施与增量验收](docs/020-融合摘要与修订验收.md) · [融合流程](docs/020-融合摘要与修订流程.svg) · 4/4 个子阶段通过，仅限模拟上游 |
| 020 视频证据 | [C 阶段实施与增量验收](docs/020-视频本地证据.md) · [处理流程](docs/020-视频本地证据流程.svg) · 已通过 6/6 个子阶段，仅限隔离环境 |
| 通用 AI 文本对话与模型选择 | [4 家 12 个手动模型，自动调用暂停](docs/020-通用AI接口.md#本机手动目录) · [逐模型验收](docs/026-本地验收与联调清单.md#020-十二模型手动目录) · [统一接口与添加模型](docs/020-通用AI接口.md) · [调用流程](docs/020-通用AI接口流程.svg) · [供应商模板](ai-providers.env.example) · [旧 DeepSeek 接口](docs/020-本地内容加工.md#云端-deepseek-文本对话) |
| 阅读、选区定位与事件游标 | [中台接口与跨项目验收项](docs/021-阅读定位与事件.md) |
| 原文完整播报、AI 摘要朗读和媒体摘要预生成 | [听模式接口、启动与本地验收](docs/022-按需朗读.md) |
| 中台引用授权与社区集成 | [来源许可、授权与撤销接口](docs/023-引用与社区交接.md) |
| 已有检索、原文与摘要工具 | [身份、引用、审计与索引健康](docs/025-Agent数据接口.md) |
| 026 本地验收与待联调场景 | [需求第 18 节验收清单和复测命令](docs/026-本地验收与联调清单.md) |

## 第一次使用

1. 打开[本机工作台](http://127.0.0.1:18761/ui/)。已有成员令牌可直接登录。首次创建自己的管理员身份时，在 Data_Platform 目录执行下面的命令，将组织和姓名替换为自己的值。此命令每执行一次都会创建一名成员，请保存首次生成的令牌。

   ```powershell
   $key = docker compose run --rm --no-deps -T migrate python -m app.identity --org "我的企业" --name "我的姓名" --role admin
   $key.Trim() | Set-Clipboard
   ```

2. 把令牌粘贴到“本机成员令牌”，点“进入工作台”。在“批量导入”选择 [初始关注文档.json](docs/初始关注文档.json)，选“个人”或“企业公共”，先“预览文件”，核对后“确认导入有效行”。同一个管理员身份可维护这两种来源。归属按本次导入选择。

   公众号 JSON 可分别提供 `公众号名称` 和 `采集名称`。正式任务按库内采集名称搜索，按已绑定的微信账号 ID 核验。改版清单中的同名项会进入重复核对，保留原关注状态。见[005 导入核验](docs/005-导入核验.md)和[016 公众号修正复测](docs/026-本地验收与联调清单.md#016-公众号采集名称与定向重试)。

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
5. 摘要使用 DeepSeek，需启用来源的摘要留存和 DeepSeek 加工。朗读使用本地 Qwen TTS，需启用来源的音频留存。按内容 ID 和版本调用各自的接口。 [DeepSeek 摘要](docs/020-本地内容加工.md) · [按需朗读](docs/022-按需朗读.md)

## 本地启动

### Windows 主机 API

当前本机采用[010 主机直连](docs/010-本地基础验收.md#主机直连)。已有数据库、对象存储和 Python 环境时，从 Data_Platform 目录用 PowerShell 7.4 运行以下命令。主 API 使用 Windows Python，仅监听 127.0.0.1，不需要转发容器。已运行时无需重复启动。

```powershell
docker compose -f compose.yaml -f compose.host.yaml up -d --no-deps --wait db objects
./scripts/start-local-api.ps1
Invoke-RestMethod -NoProxy http://127.0.0.1:18761/health
```

主机模式的存储维护命令保留两个 `-f` 参数，避免仅使用基础配置重建时丢失直连端口。参见[连接池配置及启动依赖](docs/010-本地基础验收.md#主机直连)和[稳定性验收](docs/026-本地验收与联调清单.md#010-主机直连与接口稳定性)。

### 容器环境验收

从 Data_Platform 目录执行以下 PowerShell 命令。初次启动需要 Docker、Compose 及可访问的镜像和 Python 包源。

```powershell
./scripts/init-local.ps1
docker compose build api
docker compose up -d --wait
./scripts/check-foundation.ps1
```

API 仅监听本机，默认健康检查为 [GET /health](http://127.0.0.1:18761/health)。数据库仅在 Compose 网络内开放，密码在被 Git 忽略的本地 .env 中。使用 docker compose down 停止服务并保留命名卷。

033 起，先运行 `./scripts/init-local.ps1` 补充身份模块独立口令。正式部署使用企业成员会话，配置可信 HTTPS 的 `DP_PUBLIC_ORIGIN`。本机可显式启用[免登录开发模式](docs/012-信息源权限.md#本机免登录开发模式)。[登录阅读站](http://localhost:4180/) 始终要求真实会话，与 4173 本机预览分离。旧令牌的时间和成员范围见[配置说明](docs/012-成员登录与企业迁移.md#启动与配置)。

## 调度四个平台的本地采集

启动 Compose 并应用迁移后，在 `Data_Platform` 目录运行 `.\.venv\Scripts\python.exe -m scripts.run_collectors`。由组织管理员开启对应平台，再设置来源的采集频率或手动提交任务。关闭平台会暂停派发该组织的新任务和重试。在已登录 Windows 微信的桌面运行公众号 worker，小红书 worker 使用本地注入的 `DP_XHS_COOKIE`。所有设置、运行历史和失败尝试都可通过 API 查询。[接口、重试和运行说明](docs/016-任务恢复.md#平台采集任务)

公众号常驻采集进程会在任务间复用临时容器，逐个确认账号并回写结果。V1 免鼠标模式支持本机离线 Python 加速，V2 保持后台只读。详见[公众号任务切换与控件耗时](docs/016-任务恢复.md#公众号任务切换与控件耗时)。

V1 支持[公众号链接异步处理](docs/016-任务恢复.md#公众号链接异步处理)。用 `--wechat-mode links --job-id <任务UUID>` 限定手动任务。微信读到链接、正文和发布时间后释放窗口，后台去重、校验原文、解析图文并归档。网页跳转验证时保留已核验的非空正文和媒体错误码。省略模式时沿用原串行采集。见[28 个失败账号复测](docs/026-公众号正文交接与失败复测.md)。

用 `GET /v1/collection-jobs` 按平台、来源、状态和时间查询总耗时及执行耗时。任务详情与异常查询可查看每次尝试的发现、详情校验、正文入库和归档耗时。[查询与耗时字段](docs/016-任务恢复.md#采集任务耗时)

## 回填抖音作品文案和媒体

从 `Data_Platform` 目录运行。需要正在运行的 Compose `api`、`objects`（RustFS）、已应用迁移的 PostgreSQL，以及主机 Python 3.12 或 3.13。首次准备本地浏览器环境可执行以下命令。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install playwright==1.65.3
.\.venv\Scripts\python.exe -m playwright install chromium
```

通过 `POST /v1/sources` 添加来源时，把 `platform` 设为 `douyin`，在 `home_url` 填写作者的 `https://www.douyin.com/user/MS4w…` 公开主页。新增来源会创建数据中台本地订阅，下次运行采集脚本时进入采集列表。暂停或取消该来源的最后一条本地订阅后，下次运行会跳过它。[请求示例和旧来源匹配规则](docs/015-本地增量与对账.md#按已关注的抖音主页采集)

程序先检查作者主页「作品」栏，再打开候选作品详情页核对作品 ID 和作者主页。主页异常时，仍可处理[初始关注清单](docs/初始关注文档.json)中对应作者的历史样本或命令行补充的公开链接。

首次为新来源启用本机存储时，管理员在项目根目录初始化缺少的文案、原文快照、图片和视频留存策略。可用 `--handle "博主名称"` 只处理指定名称。已有策略优先，新增策略默认关闭导出。

```powershell
docker compose run --rm --no-deps -T -v "${PWD}:/workspace:ro" -w /workspace --entrypoint python migrate -m scripts.archive_douyin_history --enable-storage
```

```powershell
.\.venv\Scripts\python.exe -m scripts.collect_douyin_history --resume
.\.venv\Scripts\python.exe -m scripts.collect_douyin_history --handle "大锅饭评房记" --post-url https://www.douyin.com/video/7433839751947406611 --resume
```

`--resume` 跳过详情和媒体已核实的作品，补查新作品及失败项。省略它会重新核对已知作品。`--max-pages` 控制每个主页本轮向下浏览的批数，`--max-posts` 控制每个作者本轮读取的详情数。各账号断点按公开主页 ID 写入 `.local/douyin-history/`，结构为 `posts → 作品 ID → observations → douyin`。文案、版本、来源和附件索引保存到 PostgreSQL；原文 JSON、封面、作品图片、视频文件保存到 RustFS 的 `tang-content` 桶。写入后核对对象非空及字节数，下载时计算的 SHA-256 随附件登记。用 `--archive-only` 可直接重放已有断点。查看该目录的 `archive.json`（指定账号时为 `archive-selected.json`）核对内容 ID、版本、文件角色、对象键、字节数及写入结果。未取得作品视频或图集，或有文件归档失败时，命令返回非零状态。[004 采集范围](docs/004-接入可行性.md) · [018 存储记录](docs/018-分层存储验收.md)

## 采集 X 关注账号的最新一条

`POST /v1/sources/{id}/collection-jobs` 直接从 X 账号主页选出一篇最新可见原帖，核验身份后按需读取该帖详情。复用现有 worker，跳过转发、回复和已完成的帖子。关注列表同步昵称，保留自定义名称。详情返回原帖时间、长文、图片、视频和封面。本路径关闭自动摘要和听前准备。[配置、读取与验证](docs/015-本地增量与对账.md#x-每个关注账号只取最新一条) · [32 个关注账号实测](docs/026-本地验收与联调清单.md#015-和-016-x-增量实测)

## 用代码回填 X 公开收录页

以下是独立的历史样本工具。日常增量任务不会调用这些收录站或使用其旧缓存。

从项目目录执行下面命令。运行前需应用数据库迁移。脚本从 PostgreSQL 读取仍在关注且状态正常的 X 用户名，在 XOutlier 和 OffMedian 发现帖子，随后逐条检查 Sotwe 的公开详情页。每条帖子独立提取正文、图片和视频，同一帖可以同时包含三者。识别后默认下载图片、视频和独立封面，并写入本机 RustFS；无需模型或 X API 凭据。运行前启动本机对象服务（`docker compose up -d objects`）。

```powershell
docker compose run --rm --no-deps -T -v "${PWD}:/workspace" -w /workspace api python scripts/collect_x_history.py
```

结果保存在 `.local/x-history/<用户名>.json`，全清单汇总在 `.local/x-history/summary.json`。在信息源工作台添加 X 来源或重新关注后，可在命令末尾加 `--handle openAI` 单独更新账号。取消关注后下次采集跳过该来源，同一账号仍有其他有效关注时继续采集。使用 `--resume` 续跑中断的页面，发现新帖子应正常运行而不加 `--resume`。每个账号按原帖 ID 合并观测并保留各收录页的链接和文本，文本可能是节选。脚本只跟随同一账号页面公开标注的下一页。收录范围和停止原因见[004 接入可行性](docs/004-接入可行性.md)。结果保存在本地文件，生产内容库继续使用获准导入流程。

已有本地索引时，下面的命令直接复用帖子 ID，跳过索引抓取。默认复用按当前规则核对成功的详情，按帖保存进度。加 `--refresh` 可重新读取已核对的详情；只复查无索引文字的帖子可加 `--no-index-text`。只需更新索引时，在前一条索引命令末尾加 `--index-only`。

```powershell
docker compose run --rm --no-deps -T -v "${PWD}:/workspace" -w /workspace api python -m scripts.collect_x_media
```

默认报告在 `.local/x-history/media-all.json`。其中 `index_text` 是索引文字，`detail_text` 是匹配到同一作者和帖子 ID 后读到的详情文字，两者都可能是节选。`content_parts` 列出识别到的正文、图片、视频；仅含链接的文字保留原值，单独的链接不计作正文。未在详情页看到附件、作者不匹配和读取失败分开记录。附件包含图片地址、视频播放地址和可用封面。

媒体保存在本机 RustFS 的 `tang-x-media-local` 桶。下载清单 `.local/x-history/archive.json` 按原帖列出字节数、SHA-256 和对象键。上传并回读校验成功后删除本地下载副本。下载与回读校验期间可查看 `archive-progress.json`。仅需识别时加 `--references-only`。

补传或校验媒体可直接运行下面命令。程序回读校验已有 RustFS 对象。RustFS 暂不可用时会记录 `local_only`，服务恢复后重跑即可补传。图片、视频和封面分开计数。此专用桶独立于企业内容库，企业内容版本、授权导出和保留期仍通过[对象存储流程](docs/018-分层存储验收.md)管理。

```powershell
docker compose run --rm --no-deps -T -v "${PWD}:/workspace" -w /workspace api python -m scripts.archive_x_media
```

## 微信公众号最新文章采集

2026-12-13，008 文章阅读升级使用迁移 031、032 和 Pillow。先更新应用镜像并执行迁移，再启动同版本的 API 和调度器，移动预览需同步重建。列表自带封面和阅读状态，详情按 `layout_source` 区分原始顺序和归档配图。6 个关注公众号的 8 篇样本经核验，8 张原封面、40,557 个正文字符及 73 处正文图片均可从接口读取。

管理员可用 `PUT /v1/collectors/wechat/settings` 设置 `collector_type`，手动任务也可单独指定版本。兼容默认值 `weixinmp_v1` 可能恢复微信窗口。需要在最小化状态工作时，明确选择 `weixinmp_v2`。后台任务固定使用独立的 `WeixinMp-Background.exe`，只读微信已渲染页面和本机公众号主页索引。没有足够的最新发布证据时会记录失败，不会打开微信或自动切至原版。单独的 `snapshot` 命令可导出带时间标记的快照。压缩包原版 `WeixinMp-Python.exe` 保留自动导航。[切换与后台诊断](docs/016-任务恢复.md#公众号采集器版本)

独立桌面实验版 [WeixinMp-Isolated](tools/weixinmp_isolated/README.md) 仅提供 Windows 命令行。工作桌面已有微信时，真实搜索和最新采集直接停止。可用 `probe` 在独立测试窗核验本机已有主页及正文，结果标为快照。当前中台仍只分派原有两个版本。

在 Windows 的 Data_Platform 目录运行。需要已启动并完成迁移的 Compose 数据中台，以及已登录的 Windows 微信 4.2.1.52。来源须处于活跃关注状态，且已允许保存正文和原始快照。用 `GET /v1/sources` 返回的公众号来源 ID 指定任务。

```powershell
uv run --no-project --python 3.12 python -m scripts.collect_weixinmp --source-id <来源UUID> --run-weixinmp
```

新文章统一由本地 Windows 微信发现。采集程序从当前登录会话读取每个来源的最新一篇，保存原文链接和可读取的正文。入库时可从该链接的微信原文页补全正文或媒体。原文页不可读时保留本地导出及详情状态。正文入 PostgreSQL，快照和可下载媒体入 RustFS。批量采集使用下方命令，恢复时沿用同一个检查点目录，每次新采集使用新目录。[015 采集说明](docs/015-本地增量与对账.md#windows-微信公众号采集)

采集器优先读取文章标题下的完整发布时间。后续取得更精确的时间时，入库会独立更新发布时间并保留已有正文。

```powershell
uv run --no-project --python 3.12 python -m scripts.weixinmp_batch --checkpoint .local/weixinmp/latest
```

微信窗口被遮挡或未登录时，批次会保存进度并暂停，恢复后从同一目录续跑。
采集成功或异常退出时，程序会尝试关闭本次打开且能确认归属的微信页签。清理失败会输出提示。

仅重跑失败账号时，沿用原检查点目录并加 `--retry-failed`。可用 `--attempts` 调整每个账号的尝试上限，默认 2 次。
公众号在微信里的实际写法可通过清单中的 `采集名称` 指定。原清单名称用于对应已有来源和任务记录。

单账号或批量命令可以加 `--no-mouse`。脚本用 Windows UI Automation 和微信窗口内的定向消息，微信客户端仍可能自行弹窗或切换焦点。[运行和验证](docs/015-本地增量与对账.md#不抢鼠标模式)
首次真机抽测前 10 个公众号，全部取得原文链接，其中 4 个取得正文。

## 重放微信公众号历史检查点

从 Data_Platform 目录运行，依赖 Compose 的应用镜像、已迁移的 PostgreSQL 和 RustFS。该入口只处理 `.local/wechat-history/` 中已经保存的文章和媒体引用。可以用 `--account` 指定一个有效关注的账号，省略时处理所有仍有效关注的账号。

公众号文章入 PostgreSQL 的 `data.contents`，版本和媒体引用入 `data.content_versions`。RustFS 的 `tang-content` 桶保存逐篇 JSON 快照、正文配图、封面和有文件直链的视频。`data.content_objects` 通过内容 ID、版本、对象键和 SHA-256 关联文件，首次写入后回读校验。播放器和直播预约只登记引用。此前抽验的两张图片保留在旧桶 `tang-wechat-media-local`。

已有文章用 `--media-only` 从本地断点入库。下例写入正文、快照及媒体引用，去掉 `--references-only` 即同时下载媒体。可以用 `--article-id` 限定一篇文章。本机首批来源已配置存储策略。新环境可在有关注账号断点后，用 `migrate` 服务运行同一模块的 `--media-only --enable-storage` 来初始化缺失策略，已有策略优先，初始导出权限关闭。

```powershell
docker compose run --rm --no-deps -T -v "${PWD}:/workspace" -w /workspace api python -m scripts.collect_wechat_history --account "罗辑思维" --media-only --references-only
```

归档结果见 `.local/wechat-history/media.json`（指定账号为 `media-selected.json`）。`persistence.ready` 按角色统计文件，`persistence.failures` 给出失败的对象和原因。要仅补传未完成的文件，请用 `--media-only --retry-missing`，可加 `--account` 限定账号。按文章核对正文、数据库对象索引和 RustFS 实际字节的方法见[018 存储验收](docs/018-分层存储验收.md)。

## 在已登录的 Chrome 中采集小红书笔记

打开 Chrome 扩展管理页，启用开发者模式，选择「加载已解压的扩展程序」，选中 [browser/session-collector](browser/session-collector)。点击扩展图标即可开始，默认作者为扯谈艺术家。登录、续跑、导出与入库见[004 小红书浏览器采集](docs/004-小红书浏览器采集.md)。

只需在终端试读一篇时，可在 Data_Platform 目录运行 `python -m scripts.probe_xiaohongshu_http`。已有获准使用的会话时，用 `--prompt-cookie` 在本机隐藏输入。[HTTP 试读与结果说明](docs/004-小红书浏览器采集.md#http-单页试读)

带有效会话试读扯谈艺术家的一篇笔记已返回 HTTP 200，拿到 20 张图的地址。该篇正文排在图中，网页文字字段为空。[004 实测记录](docs/004-小红书浏览器采集.md#http-单页试读)

用 `scripts.persist_xiaohongshu_history` 可将已采集的笔记和配图写入共用内容库，也可用 `--url` 在同一次运行中请求并入库。按来源及笔记 ID 去重，重跑时继续归档缺失附件。[014 小红书入库命令](docs/014-本地内容入库.md#小红书笔记入库)

已有已关注的小红书来源时，可用 `--account "扯谈艺术家"` 按博主名发现并增量入库。结果含笔记标题、原文链接、内容 ID 和归档状态。[015 按博主名增量入库](docs/015-本地增量与对账.md#按小红书博主名增量入库)

## 增量测试

语音合成的长排队、断线恢复及任务复用，可按 [022 Qwen 源任务处理](docs/022-按需朗读.md#qwen-源任务清理) 运行增量检查。

听模式接入本机 Qwen 流式接口。新的语音任务可在首段到达后开始播放，后台保留完整 FLAC 缓存。[流式播报接口与部署](docs/022-按需朗读.md#流式播报)

切换音色会立即清空旧播放缓冲。新音色需要合成时，可打断当前版本的旧音色生成并优先播报。[切换音色接口与验证](docs/022-按需朗读.md#切换音色时打断生成)

按改动选择实施编号。例如预算调整用 `./scripts/check-local.ps1 -Feature 011 -Case budget`，划线定位用 `./scripts/check-local.ps1 -Feature 021`。添加 `-Preview` 可先查看用例。同一提交涉及多个功能时可指定多个相关编号。[用例选择与依赖](docs/026-本地验收与联调清单.md)

## 维护检查

在开发用 Python 环境中安装 Ruff。规范检查默认只扫描本次新增或改动的 Python 文件，也可用 -PythonFile 指定受影响的文件。数据库迁移变更时再核对字段索引。

```powershell
python -m pip install ruff==0.11.13
./scripts/check-project.ps1
./scripts/export-schema.ps1 -Check
```

## 本机信息广场联调

手机端信息广场可通过单独启动的本机只读服务读取中台已入库的有效文章和归档配图。启动命令、接口范围和增量检查见 [021 本机信息广场联调](docs/021-阅读定位与事件.md#本机信息广场联调)。

听模式本机预览从 Knowledge&Community 运行 `./scripts/start-mobile-preview.ps1`，在浏览器打开 `http://127.0.0.1:443/` 即可试听。[022 听模式联调](docs/022-按需朗读.md#听模式播报及媒体摘要准备)
