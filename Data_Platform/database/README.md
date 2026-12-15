# 数据库表结构

[已落地表的字段、主外键、约束与索引](表字段索引.md)由运行中的 PostgreSQL 导出。迁移后运行 scripts/export-schema.ps1 更新，使用 -Check 验证文档与数据库一致。

从[表关系图、数据字典和迁移顺序](003-表结构与数据字典.md)查找设计。运行中的实际结构由 [SQL 迁移](migrations/) 决定，按文件名前缀递增，执行后的文件保留原校验和。

[016 公众号原始响应、图文结构与恢复](../docs/016-公众号原文与图文补全.md#处理与持久化)沿用 `content_versions.snapshot`、`content_objects.presentation`、RustFS 原始 JSON 及 042 的来源内身份映射。新增 JSON 约定见[阅读结构](../docs/018-分层存储验收.md#文章阅读结构)，不改变数据库结构。

[013 关注身份与订阅设计](013-关注身份与订阅设计.md) 说明账号去重、多人订阅、首采事务和权限边界。037、038 已在隔离库验证，[首轮证据](../docs/013-新增关注首轮实施.md)记录实测范围。

[020 多模态证据与摘要数据设计](020-多模态证据与摘要数据设计.md) 区分 B 阶段已实现的 7 张证据表与后续模型、发布、费用设计。[A、B 当前流程](../docs/020-版本摘要与本地证据流程.svg)和[完整目标](../docs/020-多模态摘要处理流程.svg)分开维护。034–036 已在隔离库验证，实际部署前核对运行库迁移号。

021 已部署 [个人知识 ER 图与约束](knowledge/README.md) 和 [七表字段索引](knowledge/表字段索引.md)。独立迁移 [001_private_reading.sql](knowledge/migrations/001_private_reading.sql) 依赖中台 033，单独登记并通过 `./scripts/export-schema.ps1 -Knowledge -Check` 校验。

023 已部署独立的 [002_community.sql](knowledge/migrations/002_community.sql)。[公开讨论 ER 图与约束](knowledge/023-企业讨论数据字典.md) · [社区字段索引](knowledge/社区表字段索引.md) · [部署与回退](../docs/023-观点广场实施手册.md#部署与回退)。使用 `./scripts/export-schema.ps1 -Community -Check` 单独校验。编号与下方中台迁移独立。

024 追加 [003_activity.sql](knowledge/migrations/003_activity.sql)，为知识与社区各增加三张表。[ER 图和权限](knowledge/024-互动与阅读数据字典.md) · [私人知识十表索引](knowledge/表字段索引.md) · [社区字段索引](knowledge/社区表字段索引.md) · [部署与回退](../docs/024-互动与个人知识实施手册.md#部署与回退)。

024 群组补充 [004_groups.sql](knowledge/migrations/004_groups.sql) · [群组 ER 图、字段与权限](knowledge/024-企业群组数据设计.md) · [部署与回退](../docs/024-企业群组实施手册.md#部署与回退)。社区共 13 张表，个人知识 10 张表。

公众号入库沿用现有表。按 `platform='wechat'` 在 `data.contents` 查文章，按内容 ID 和版本关联 `data.content_versions` 与 `data.content_objects`。快照、图片和视频的 RustFS 对象键、校验与复核命令见[018 分层存储](../docs/018-分层存储验收.md)。

| 版本 | 已落地的结构 | 验证与恢复 |
| --- | --- | --- |
| 001 | [基础结构](migrations/001_foundation.sql)、data 业务 schema、dp_app 运行角色；dp_meta.migrations 记录文件名、SHA-256 和应用时间 | 执行 scripts/check-foundation.ps1 验证重放与权限；事务失败自动回滚，已提交版本的恢复使用变更前备份或向前修复迁移 |
| 002 | [平台与 Provider 预算、端点、尝试账单及人工输入](migrations/002_providers.sql) | 实测脚本 tests/check_providers.py 使用事务回滚样本 |
| 003 | [组织与成员、账号、来源、订阅、配置、升级与操作记录](migrations/003_sources.sql) | 双用户 HTTP 验收 tests/check-sources.ps1 |
| 004 | [来源级显示名称、分类及标签](migrations/004_source_management.sql) | 工作台按来源编辑及批量归类 |
| 005 | [运行、同步进度、发现队列、统一内容、版本、授权关系和事件](migrations/005_content_ingestion.sql) | 本地分页、版本重放和 API 隔离 tests/check-ingestion.ps1 |
| 006 | [人工输入的调度策略、认领租期、时间窗与对账记录](migrations/006_schedule.sql) | tests/check-schedule.ps1 |
| 007 | [运行重试、心跳、死信与失败明细](migrations/007_run_recovery.sql) | tests/check_recovery.py |
| 008–009 | [全文索引、保留、版本对象与治理审计](migrations/008_storage.sql)；[正文撤权](migrations/009_body_retention.sql) | tests/check-storage.ps1 |
| 010 | [按内容版本保存加工运行、模型、提示词及结构化摘要](migrations/010_processing.sql) | tests/check_enrichment.py、实际后台运行 |
| 011 | [按对象、模型与输入版本跟踪 OCR 和 ASR](migrations/011_media_processing.sql) | tests/check-media.ps1 |
| 012 | [按版本、语音引擎、语言和音色缓存语音对象](migrations/012_speech_assets.sql) | tests/check-speech.ps1 -Browser |
| 013 | [来源引文许可、版本摘录快照与撤回记录](migrations/013_reference_grants.sql) | tests/check-references.ps1 |
| 014 | [记录成员工具调用及请求 ID](migrations/014_agent_tool_calls.sql) | tests/check-tools.ps1 |
| 015 | [可选向量产物的输入、段落与模型版本](migrations/015_embedding_versions.sql) | 当前为预留表，应用角色无读写权限，启用前单独授权 |
| 016 | [调用费用的账单依据和确认时间](migrations/016_usage_settlement.sql) | 011/budget、011/billing；历史调用继续使用原有计费状态 |
| 017 | [平台和 Provider 的每日金额预算](migrations/017_daily_budgets.sql) | 011/budget；已有配置默认沿用月预算和每日次数上限 |
| 018 | [订阅关注状态](migrations/018_subscription_status.sql) | `source_subscriptions.is_following` 保留取消关注记录，已有订阅默认关注 |
| 019 | [公众号订阅源轮询任务历史](migrations/019_wechat_feed_tasks.sql) | 已执行迁移，保留校验记录。现行采集使用本地 Windows 微信 |
| 020 | [平台采集开关、来源频率、任务租约和逐次失败记录](migrations/020_collector_jobs.sql) | `tests.check_collectors` 使用隔离的 API、worker 和 PostgreSQL 验证调度与恢复 |
| 021 | [平台采集尝试的执行与分阶段耗时](migrations/021_collector_timing.sql) | 既有尝试保留原时间戳，接口联调验证耗时、重试和租约过期 |
| 022 | [Qwen TTS 组织开关、队列与正文及摘要资产](migrations/022_qwen_speech.sql) | `tests/check-qwen-speech.ps1` 验证真实合成及归档。已有语音资产继承正文类型并保持可读 |
| 023 | [Qwen 源任务 ID 和持久化清理记录](migrations/023_speech_provider_tasks.sql) | 播报回归用真实 Qwen 按 ID 核验任务和临时 WAV 删除 |
| 024 | [语音播报格式与讲稿有效性校验](migrations/024_speech_narration.sql) | `listen-narration` |
| 025 | [版本媒体分类、摘要输入哈希及朗读状态](migrations/025_listen_media_summary.sql) | `listen-media` |
| 026 | [后台预生成与点播优先级](migrations/026_listen_preparation.sql) | `listen-media` |
| 027 | [版本摘要、发布结果与幂等重跑](migrations/027_deepseek_summary.sql) | `summary-deepseek` |
| 028 | [视频分段恢复与重试](migrations/028_video_transcript_segments.sql) | `tests/check_summary_video.py` |
| 029 | [摘要统一使用 DeepSeek 及来源专用授权](migrations/029_deepseek_summary_only.sql) | `summary`、`summary-deepseek` |
| 030 | [公众号采集器配置、任务版本和逐次质量记录](migrations/030_wechat_collectors.sql) | `tests.check_collectors` 核验版本选择、重试和监测字段 |
| 031 | [文章阅读结构与媒体角色](migrations/031_article_reading.sql) | 媒体角色、尺寸、原文引用和历史回填的摘要触发控制 |
| 032 | [阅读补录版本的加工边界](migrations/032_reading_repair_scope.sql) | 版本保留补录标记，自动摘要、转写、预生成语音跳过补录版本 |
| 033 | [成员会话](migrations/033_member_sessions.sql) | [身份 ER 图和字段](012-成员身份与来源归属.md) · [批次迁移与回退](../docs/012-成员登录与企业迁移.md#批次交接与回退)。保留原成员和来源主键，新增身份、审计及交接记录 |
| 034 | [暂停自动摘要入队](migrations/034_explicit_summary_only.sql) | 020 A，新版本不自动触发推理。配套调度器停用历史扫描，已发布稿照常可读 |
| 035 | [版本证据与本地 OCR](migrations/035_local_evidence.sql) | 020 B，清单、原始位置、解析、绑定、词框、租约、幂等与撤权 |
| 036 | [单页变动的失效范围](migrations/036_evidence_page_invalidation.sql) | 对象变化只撤掉受影响页的绑定，保留同版本其他有效文件 |
| 037 | [本地关注候选与幂等操作](migrations/037_local_follows.sql) | 成员隔离、首采回执、版本外键和停止标志 |
| 038 | [微信全名查询请求](migrations/038_wechat_profile_requests.sql) | 单成员授权、限时请求与只读索引的候选关联 |
| 039 | [独立快讯、版本事件、运行、异常与位点](migrations/039_flash_news.sql) | [015.1 ER 图及字段](015-财经快讯.md) |
| 040 | [快讯非空页提交回执](migrations/040_flash_receipts.sql) | 同一批次重放不重复计数，见[隔离验收](../docs/026-财经快讯验收.md) |
| 041 | [融合任务、模拟修订、引文与用量](migrations/041_fusion_preview.sql) | [D 阶段表定义](020-多模态证据与摘要数据设计.md#d-模拟修订与费用) · [隔离验收](../docs/020-融合摘要与修订验收.md) |
| 042 | [公众号链接交接与文章别名](migrations/042_wechat_link_jobs.sql) | [异步采集与恢复](../docs/016-任务恢复.md#公众号链接异步处理)，任务断点和来源内的文章身份映射 |
| 043 | [允许清理后的媒体删除](migrations/043_allow_media_delete.sql) | 036 的删除前触发器返回原行，保留按对象失效及级联。无新增字段，不回填历史数据 |
| 044 | [全关注采集批次、任务归属和消费进程心跳](migrations/044_collector_batches.sql) | [按平台触发和恢复](../docs/016-任务恢复.md#全关注采集批次) · [表关系](003-表结构与数据字典.md) |
| 045 | [快讯原生分类目录与金十 21 项菜单](migrations/045_flash_category_catalog.sql) | [015.9 字典与回退](015-财经快讯.md#原生分类目录) · [财联社分类比对](../docs/026-快讯原生分类对照.md) |
| 046 | [方程式新闻平台、三路原生分类、REST 接收时间](migrations/046_eqn_flash.sql) | [015.12 字典](015-财经快讯.md#方程式新闻) · [备份恢复与持续实测](../docs/026-方程式新闻常驻采集验收.md) |
