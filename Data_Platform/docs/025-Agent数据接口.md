# 025 Agent 可调用的数据中台接口

024 已增加[群组成员权限](024-企业群组实施手册.md)。本人授权后，帖子、评论、点赞和讨论收藏仍按检索时的组籍过滤。成员离组不能凭旧授权、对象 ID 或游标继续读取群内讨论。

2026-12-14 新增[个人只读检索权限与接口](024-互动与个人知识实施手册.md#私人知识与个人检索)，按登录成员的授权范围、有效期及当前数据权限取交集。默认关闭，不向外部 Agent 交付 Cookie。以下为已有接口的技术说明。独立客户端接入不在本期范围内。

调用者在 Authorization 中传递实际成员凭据。数据中台从凭据确定组织和成员。文章全文在正文展示授权范围内可读。

| 方法与路径 | 输入 | 成功结果 |
| --- | --- | --- |
| POST /v1/tools/search_contents | query，可选 platform、cursor、limit | 当前成员可见文章及下一页游标 |
| POST /v1/tools/search_evidence | query，可选 content_id、version、limit | [只读证据检索](025-多模态证据检索与验收.md)，按 search 授权筛选 |
| POST /v1/tools/search_bot_evidence | 同 search_evidence | 仅 bot 授权，返回相同引文结构 |
| POST /v1/tools/get_evidence | content_id、version、evidence_id，可选 excerpt_offset | 拒绝共享预览身份。重新验证 bot 授权与版本后回查一条引文，不可用返回 404 |
| POST /v1/tools/get_content | content_id，可选 version | 正文、段落及对应引文定位。每个定位包含内容 ID、版本、平台、作者、原始链接与段落 ID |
| POST /v1/tools/generate_content_summary | content_id，可选 version | 授权版本的摘要运行及状态，完成后返回摘要；新任务可再次调用查看进度 |
| GET /v1/tools/index-health | 成员凭据 | PostgreSQL 全文索引的有效和就绪状态 |

工具请求的成员、组织、工具名、内容 ID、HTTP 状态和时间可在 data.agent_tool_calls 查询。检索词、全文与令牌不进入该表。当前启用 PostgreSQL 全文检索和中文子串匹配。可选向量产物的模型版本、输入版本、段落、维度及时间位于 data.content_embeddings；当前尚未启用向量生成或查询。

2026-12-08，tests/check-tools.ps1 以两名权限不同的成员查询同一句话，核对一个结果与零个结果、原文段落链接、受限摘要、索引就绪与拒绝审计。这些结果只证明接口行为。个人检索隔离见[024 实测](026-本地验收与联调清单.md#024-互动消息与个人知识)。
