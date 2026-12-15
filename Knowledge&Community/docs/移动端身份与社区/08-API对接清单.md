# 08 · 移动端 API 对接清单（身份、个人知识与企业广场）

本清单供「领宽科技 · 信息广场」移动端重新设计对接使用，列出新设计页面会调用的全部服务端接口，并逐条说明限制、并发、权限，以及网关是否放行。表中内容都取自代码。无法确认的地方标「待核实」，并写明原因。

## 1. 说明与通用约定

### 1.1 数据来源与基线

- **代码基线**：提交 `ed927ca`（分支 `feat/008-reader-v2`，2026-12-15 14:27 +0800）。调研期间 HEAD 从 `915aa97` 前进到 `ed927ca`，两者之间本清单涉及的文件没有变化（`git diff --stat` 为空）。网关、`service/knowledge/`、`Data_Platform/app/` 和 `Data_Platform/database/knowledge/` 在工作区没有未提交改动。`web/mobile/` 下的 article/data/feed/reader-model/ui.mjs 有未提交改动，已核对，不涉及接口路径。
- **以什么为准**：移动端能调用哪些接口，以同源成员网关 `Knowledge&Community/scripts/serve-members.mjs` 的白名单为唯一依据。`routes`（L33-49）转发到中台 `127.0.0.1:18761`，`privateRoutes`（L51-73）转发到知识服务 `127.0.0.1:18765`，网关先匹配 `privateRoutes`（L197-198）。接口的行为以两个服务的源码为准。
- **本机核对**：只读访问了 18761 和 18765 的 `/health`（均返回 200）和 `/openapi.json`。中台有 133 个操作，知识服务有 68 个（含 `/health`），与源码一致。网关端口 4180 未运行，没有实测网关；网关的行为都是读代码得出的。
- **范围外**：快讯 `/v1/flash-news*`、朗读 `/v1/speech*` 与 `/v1/contents/.../speech|processing`、摘要与融合分析（`/analysis`、`/bridge/*`）、来源导入和采集管理（`/v1/source-imports/*`、`/v1/source-categories/batch`、`/v1/sources` 的写操作和 runs、`/v1/monitoring`）。这些接口不进入表格。
- **记号**：`KC/` 指 `Knowledge&Community/`，`DP/` 指 `Data_Platform/`。「网关 Lnn」指 `KC/scripts/serve-members.mjs` 第 nn 行。只写文件名的 `.py` 指知识服务 `KC/service/knowledge/` 下的文件，中台文件写 `DP/app/...`。前端文件 `*.mjs` 在 `KC/web/mobile/` 下，`account.js` 指 `DP/app/web/account.js`（网关以 `/ui/account.html` 提供的登录与成员中心页面）。
- **接口总数**：第 2 节表格共 **103 行**，对应服务端 **100 个操作**：中台 33 个，知识服务 67 个（不含 `/health`）。行数与操作数不同，是因为 `GET /v1/knowledge/{kind}`、`GET /v1/community/{target}/{id}`、`GET /v1/community/me/{kind}` 各拆成了多行，而 `GET /v1/contents/{id}` 和它的版本路径合成了一行。100 个操作中网关放行 99 个，未放行的是 `POST /v1/sources/{id}/contents/{cid}/references`（见 3.1）。

### 1.2 入口、会话与请求头

- **同源**：以下情况网关一律返回 403 `{"code":"origin_denied"}`：Host 不符、带 `Authorization`、`Origin` 不是正式域名、`Sec-Fetch-Site: cross-site`、非 GET 请求不带 Origin（网关 L183-188）。非 GET 请求转发前，网关会把 Origin 改写成正式域名（L135）。
- **白名单外的请求**：GET 会落到静态资源判断，返回 404 `{"code":"not_found"}`；其他方法返回 405 `{"code":"method_not_allowed"}`（L200、L211）。路径里的 UUID 必须小写，因为白名单正则是 `[a-f\d-]{36}`。
- **会话 Cookie**：`__Host-tang_session`（本地 `DP_ENV=local` 时为 `tang_session`），属性为 HttpOnly、SameSite=Lax、Secure（本地除外）、Path=/、Max-Age=604800（`DP/app/session_store.py:17,44-54`）。网关只转发这一个 Cookie（L81-88）。前端读不到 Cookie，也不需要读。
- **会话期限**：登录时设定空闲期限 `idle_until = now + 12 小时`、绝对期限 `expires_at = now + 7 天`（`DP/app/login.py:160-165`）。请求经过会话解析时，如果距上次记录已超过 5 分钟，就把空闲期限续到 `min(expires_at, now + 12h)`。以下请求不续期：`/v1/auth/session`、以 `/stream` 或 `/processing` 结尾的路径、含 `/jobs/` 的路径（`session_store.py:124-134`）。所以前台反复调用 `/v1/auth/session` 不能让会话保持活跃。
- **X-Session-ID**：可以不带；带了就必须等于当前 `session_id`，否则返回 401 "Session expired"（`session_store.py:122-123`）。`member-session.mjs:35-45` 会给所有 `/v1/`、`/v2/`、`/bridge/` 请求自动加上这个头。
- **X-CSRF-Token**：需要会话的非 GET/HEAD/OPTIONS 请求都必须带。值取自登录响应或 `GET /v1/auth/session` 的 `csrf_token`，即 `sha256("csrf/v1/" + Cookie 值)` 的十六进制（`session_store.py:27-29`）。不符返回 403 "Invalid CSRF proof"（`session_store.py:102-107`）。登录、激活、重置这三个接口不校验 CSRF，但要求同源 JSON：`Content-Type` 必须恰好是 `application/json`，且不能带 `Authorization`，否则返回 403 "Same-origin JSON required"（`login.py:83-90`）。
- **写校验**：知识服务的所有写入（包括广场、群组和发布预览）都会在事务里重新锁定并校验会话和成员状态（`store.py:33-41` 调用 `require_current`）。会话一旦被撤销或成员被停用，之后的写入立即返回 401 "Session expired"。
- **401 的现有处理**：`member-session.mjs` 遇到任何 401，都立即跳转 `/ui/account.html?reader=1`（L5、L8-13、L43）。它在 BroadcastChannel `tang-auth` 上收到消息时也会跳转（L29），`account.js` 登录成功后会发这条广播（`account.js:92`）。
- **头部透传**：网关转发给上游的请求头只有 `content-type`、`if-match`、`range`、`accept`（L130-132），外加上面三项凭据。转发回前端的响应头只有 `content-type`、`etag`、`content-range`、`accept-ranges`、`x-request-id`、`retry-after`、`set-cookie`、`x-accel-buffering`（L167-170）。所有响应都被强制加上 `Cache-Control: private, no-store`（L179）。
- **服务端审计**：两个服务都装了同一个会话中间件。已认证的写请求（路径以 `/v1/auth/`、`/v1/admin/`、`/v1/me` 开头的除外）和所有状态码 ≥400 的已认证请求，都会写一条审计，动作名是「方法 + 路由模板」，没有对象 ID（`session_store.py:161-163,212-231`）。

**权限列的缩写**（用于第 2 节表格）：

- 会话：有效的登录会话（成员在职，会话未撤销、未过期，X-Session-ID 一致），否则 401。
- CSRF：需要带 X-CSRF-Token；网关已保证同源。
- 写校验：写事务内重新锁定校验会话，见上。
- 管理员：`role=admin`，否则 403。
- 近验：10 分钟内验证过密码，否则 403，detail 为 "Reauthentication required"（`session_store.py:157-158`）。登录本身也算一次验证，因为会话的 `reauthenticated_at` 默认等于创建时间（`DP/database/migrations/033_member_sessions.sql:40`）。
- 本人：按（组织, 成员）做行级隔离，只能读写自己的记录。别人的记录一律返回 404，管理员也一样（`store.py:55-66`）。
- 文章可读：文章 active，且来自企业来源或本人的私有来源（`DP/app/contents.py:14-16`），否则 404。
- 群组可见：群组内容只对该群组的在职成员可见，管理员没有例外（`DP/database/knowledge/migrations/004_groups.sql:83-92`）。

### 1.3 请求体上限（网关 L136）

| 路径 | 上限（字节） | 超限时 |
|---|---|---|
| `/v1/community/*` | 1,800,000 | 413 `{"code":"body_too_large"}` |
| 其他转发到知识服务的路径（`/v1/knowledge/*`、`/v2/contents/*/anchors/resolve-batch`） | 524,288 | 同上 |
| `/v1/me/avatar` | 2,097,152 | 同上；服务端另有同样的上限，返回 413 "Image too large"（`DP/app/accounts.py:193-194`） |
| `/v1/source-imports/*` | 3,100,000 | 范围外 |
| 其他中台路径 | 65,536 | 同上 |

### 1.4 并发控制：If-Match 与 ETag

- 只有 `GET /v1/me` 和 `PATCH /v1/me` 会返回 `ETag` 响应头（`accounts.py:98,131`）。其他资源的修订号在响应体的 `revision` 字段里，前端要自己拼成 If-Match。
- 中台身份类接口（`PATCH /v1/me`、`PUT/DELETE /v1/me/avatar`、`PATCH /v1/admin/members/{id}`）接受 `"N"` 和 `N` 两种写法（`accounts.py:44-48`）。知识服务的划线、笔记、收藏夹、收藏、阅读进度和群组接口只接受带双引号的 `"N"`（`store.py:69-74`）。**前端请统一发 `"N"`**。注意 `account.js:35` 发的是不带引号的写法，只能用于中台。
- 缺少 If-Match 返回 428 "If-Match required"。不匹配返回 412：知识服务为 "Stale revision"，中台为 "Refresh and retry"。两个特例：阅读进度没有记录时返回 412 "Visit no longer exists"，收藏不存在却带了 If-Match 时返回 412 "Bookmark no longer exists"。
- 网关不转发 `If-None-Match`（L130），所以没有 304 协商缓存。
- 收到 412 时：保留用户草稿，重新读取最新版本，提示「另一端已修改，请核对后再提交」（现有文案见 `knowledge.mjs:14`；阅读进度的 412 会读取对端进度后提示，见 `reading-progress.mjs:68-83`）。
- 以下写入不需要 If-Match：点赞、收藏讨论（目标状态式的 PUT/DELETE，本身幂等）；通知已读；Bot 授权（整体替换）；来源引用许可 PUT（后写覆盖）；发帖与评论（用 operation_id）；群组创建（用 operation_id）；首次收藏文章。

### 1.5 operation_id 幂等

- operation_id 由前端用 `crypto.randomUUID()` 生成。同一次用户意图的重试复用同一个值；用户改了内容，就必须换新值（例如 `community.mjs:209-210` 在输入变化时会重新生成）。
- 服务端有三套实现：
  - **个人知识**（新建划线、重新关联、新建笔记、新建收藏夹、记录打开）：在 `knowledge.operations` 里存 `sha256(类型 + 请求体)`（`store.py:82-104`）。同号同内容返回原资源；如果资源已删除，重放返回 404，不会复活。同号不同内容返回 409 "Operation does not match"。请求失败时整个事务回滚，同一个号可以再用。
  - **广场发布**（观点、文章评论、观点评论、回复）：在 `community.operations` 里存 HMAC 指纹，覆盖目标、路径参数和草稿，不含 operation_id 和 preview_token（`publication.py:262-272`）。重放返回原条目的当前视图（已撤回的观点返回 404，评论返回墓碑）。重放判断发生在预览校验之前，所以令牌过期后重放仍能拿到原结果。改了内容返回 409 "Operation reused"。
  - **群组创建**：指纹为 `sha256([名称, 排序后的名单])`（`groups.py:139-152`），改了内容返回 409 "Group operation reused"。
- 预览接口 `POST /v1/community/publication-previews` **不接受** operation_id：Draft 模型禁止多余字段，带上会返回 422。前端发预览前要去掉这个字段（`community.mjs:218`）。
- 以下创建接口没有 operation_id：`POST /v1/admin/members`（login 重复返回 409）；`POST /v1/community/reports`（同一人对同一目标只保留一条待处理举报，重复提交返回已有的那条）。

### 1.6 preview_token

- 格式为 `{10 位到期 Unix 秒}.{64 位十六进制}`（`publication.py:91`），有效 300 秒（L202-203）。预览响应里同时给出 `expires_at`。
- 签名绑定以下内容：本人（组织、成员）、session_id、草稿的全部字段（含图片，不含 operation_id 和 preview_token）、服务端生成的引用卡、来源许可的 updated_at、到期时间，以及群组 revision（L208-218）。所以换设备或重新登录、改动任何一个字、换图、群组名单变化、许可被修改，都会让令牌失效。
- **必须先预览**：所有观点（`POST /posts`）；文章评论中的选句评论（selection_comment）和所有群组内可见的评论。**不需要预览**：观点下的评论和回复（Reply 模型）；企业内可见的纯文字文章评论（`publication.py:282-283`）。
- 缺少令牌返回 428 "Preview required"；令牌过期或内容有变化返回 409 "Preview expired or changed"（L205-206、L221-223）。前端遇到 428 应先走预览；遇到 409 应重新预览，让用户再次确认可见范围和引用卡。
- 预览本身不签发引用授权，确认发布时才签发（L224-231）。

### 1.7 分页

- 列表统一返回 `{items, next_cursor}`，`next_cursor` 为 null 表示没有更多。**所有列表都不返回总数**。
- 游标类型：
  - UUID（上一页最后一条的 id）：观点和评论列表、广场搜索、举报队列、划线和笔记（id）、文章收藏（content_id）、成员列表（user_id）、`/v1/contents`。
  - 整数序号：阅读历史（visit）、我的点赞和收藏（seq）、通知（seq）。
  - 审计：只有 `offset`（0-100000）加 `limit`，没有游标（`accounts.py:370-388`）。
- limit：知识服务为 1-50，默认 30；`GET /v1/contents` 为 1-100，默认 30；`GET /v1/admin/members` 和审计为 1-100，默认 50；Bot 检索每次固定扫描 30 条。
- 资料库、历史、相关观点等接口先分页、后过滤掉不可见的条目，所以一页可能不足 limit 但 `next_cursor` 不为空。**不能用「本页不足 limit」判断是否到底**。
- 如果游标指向的记录在翻页前被删除或撤回：观点列表返回 404（`discussion.py:239-242`），资料库返回 404（`reads.py:153-154`），广场搜索返回空页（`engagement.py:211`）。前端遇到带游标请求的 404，应从第一页重新加载。

### 1.8 错误体、错误码与前端提示

- **服务端错误体**为 `{code, message, detail, request_id}`。`code` 是 HTTP 状态名的小写；服务运行在 Python 3.12，所以 422 是 `unprocessable_entity`，413 是 `request_entity_too_large`。`message` 和 `detail` 通常是同一句英文。422 的校验错误中，`detail` 是 `[{loc,msg,type}]` 数组，`message` 是 "Invalid request"（`DP/app/http_errors.py:16-26,51-54`）。响应头 `X-Request-ID` 可用于问题反馈。
- **网关自身的错误体**只有 `{code}`，取值为 `origin_denied`(403)、`body_too_large`(413)、`method_not_allowed`(405)、`not_found`(404)、`upstream_unavailable`(503)，以及只用于 bridge 和分析的 `platform_auth_required`(401) 与 `csrf`(403)（L75-79、L222-223）。
- **前端应按 HTTP 状态码分支，不要依赖英文 message 或 code 字符串**。唯一的例外：中台 403 且 `detail == "Reauthentication required"` 时，要弹出密码验证，通过后重放原请求（现有做法见 `account.js:43-46`）。

| 状态码 | 含义（典型来源） | 前端提示与处理 |
|---|---|---|
| 401 | 未登录、会话过期或被撤销、X-Session-ID 不符；登录接口的凭据错误 "Invalid credentials" | 普通接口：跳转登录并记下当前路由，登录后返回。登录页：「企业代码、账号或密码不正确，或账号未激活、已停用」 |
| 403 | CSRF 或来源不符；角色不足；需要近验；当前密码错误；引用许可不允许（No permission to quote / Article citation is unavailable / Selection exceeds the permitted excerpt）；群组观点不能引用到群外；Bot 资源未授权；正文不可读 "No authorized text" | 需要近验时弹密码框；其他情况提示「当前没有操作权限，或来源许可已变更」 |
| 404 | 对象不存在，或无权看到（统一隐藏）；别人的私人对象；观点已撤回；不是作者本人去撤回；群组未加入或已归档 | 「内容已撤回或当前不可见」，并从当前列表移除 |
| 409 | 状态冲突：收藏夹、群组或 login 重名；operation_id 被复用；预览过期或有改动；举报已处理；群组已归档；评论已移除不能回复；选区需先重新关联；最后一位管理员；No change；Cleared visit | 「内容或状态已变化，请刷新后再试」；预览类 409 自动重新预览 |
| 412 | 修订号过期 | 保留草稿，重新读取后再提交 |
| 413 | 请求体超限（网关）或头像过大 | 「图片或文字过长」 |
| 415 | 头像请求的 Content-Type 不是 `application/octet-stream` | 属于前端实现错误，不应出现 |
| 422 | 字段校验（长度、范围、枚举、多余字段）；选区与原文不符；弱密码；激活或重置码无效、过期；图片无效；举报自己的内容 "Use withdrawal"；用社区接口收藏文章 "Use article bookmarks"；群组名单含非在职成员 | 按接口给出具体提示 |
| 428 | 缺 If-Match 或缺预览 | 前者属于前端实现错误；后者自动先走预览 |
| 429 | 登录、密码验证、激活、重置被限流（10 分钟窗口：同账号 10 次、同来源 90 次），响应头带 `Retry-After: 600` | 「尝试过于频繁，请 10 分钟后再试」，按钮倒计时 |
| 500 | 未处理的异常，带 request_id | 「服务出错」，附 request_id 便于反馈 |
| 503 | 数据库不可用（`session_store.py:197-200`），或网关连不上上游 `upstream_unavailable` | 「服务暂时不可用」，提供重试；只读请求可以自动重试一次 |

## 2. 接口表

列含义：「网关」指 `serve-members.mjs` 是否放行（附行号）；「现有前端」写文件名和行号，前端文件路径约定见 1.1；「新设计路由」写本接口服务的设计稿页面。

### 2.1 身份与会话（中台 `DP/app/login.py`）

| 方法 路径 | 用途 | 关键请求字段（含限制） | 关键响应字段 | 并发与幂等 | 服务端权限校验 | 网关 | 现有前端 | 新设计路由 |
|---|---|---|---|---|---|---|---|---|
| `POST /v1/auth/login` | 登录并签发本设备会话 | `org_code` 1-64、`login` 1-64（服务端去空格转小写）、`password` ≤128、`device_label` 1-64（默认「浏览器」）；不接受其他字段（422）；Content-Type 必须为 application/json | Set-Cookie；`org_id, user_id, role, org_code, login, nickname, revision, session_id, expires_at, idle_until, csrf_token, permissions[]`（`login.py:113-119`） | 非幂等，每次成功新建一个会话；请求已带旧 Cookie 时，旧会话被标记为 replaced（L154-159）；限流：同账号 10 次、同来源 90 次/10 分钟，超出返回 429，带 Retry-After: 600（L83-110） | 匿名；同源、非跨站；成员须在职且已设密码；任何失败都返回 401 "Invalid credentials"（L138-169） | 是（L41） | account.js:81-95（L89 设设备名） | `#/login` |
| `GET /v1/auth/session` | 读当前会话：启动校验、取 csrf_token、判断角色 | 无 | 同登录响应（无 Set-Cookie） | 只读；**不续期**（`session_store.py:124-128`） | 会话 | 是（L40）；网关自己也用它判断首页跳转（L90-97、L201） | member-session.mjs:16；account.js:227 | 所有页面启动时；`#/login`（已登录则跳走） |
| `GET /v1/auth/sessions` | 列出本人未过期的登录设备 | 无，不分页 | `items[]{id, device_label, created_at, last_seen_at, expires_at, current}`，按最近使用倒序（L180-191）；不含 IP 和 UA | 只读 | 会话；只返回本人当前代次（auth_epoch）的会话 | 是（L40） | account.js:137 | `#/me/security` |
| `DELETE /v1/auth/sessions/{device_id}` | 下线本人某台设备（可以是本机） | 路径参数 device_id | `{status:"revoked"}`；是本机时同时清除 Cookie（L194-206） | 对已撤销的本人设备重复调用仍返回 revoked | 会话 + CSRF；不是本人的设备返回 404 "Device not found"；不需要近验 | 是（L44） | account.js:142 | `#/me/security` |
| `POST /v1/auth/logout` | 退出本机 | 无 | `{status:"revoked"}`，并清除 Cookie（L215-218） | — | 会话 + CSRF | 是（L41） | account.js:151 | `#/me/settings`、`#/me/security` |
| `POST /v1/auth/logout-all` | 退出全部设备（含本机） | 无 | `{status:"revoked"}`，并清除 Cookie；auth_epoch+1，撤销全部会话，作废未用的激活码和重置码（L221-229；`session_store.py:77-94`） | — | 会话 + CSRF + 写校验；不需要近验 | 是（L41） | account.js:152-154 | `#/me/security` |
| `POST /v1/auth/reauthenticate` | 敏感管理操作前再次验证密码，有效 10 分钟 | `current_password` ≤128 | `{status:"confirmed"}`（L248-259） | 限流（verify 桶）：同成员 10 次、同来源 90 次/10 分钟，超出返回 429 | 会话 + CSRF + 同源 JSON；密码错误返回 403 "Current password is incorrect"（L243） | 是（L41） | account.js:43-46（收到 Reauthentication required 时弹窗后重放）、:62 | `#/me/admin/members` 等管理页的弹窗 |
| `POST /v1/auth/password/change` | 修改密码 | `current_password` ≤128；`new_password` 15-128，去掉首尾空白后至少 5 种不同字符，且不在弱口令表中（L55-73） | 204；清除 Cookie，撤销本人**全部**会话（含本机）（L276-286） | 与 reauthenticate 共用限流，超出返回 429 | 会话 + CSRF；当前密码错误返回 403；新旧密码相同返回 422 "Choose a different password"；弱口令返回 422 | 是（L41） | account.js:155-158 | `#/me/password` |
| `POST /v1/auth/activate` | 用管理员签发的激活码首次设置密码 | `ticket` 20-128；`new_password` 15-128（强度规则同上） | 204；不会自动登录（L319-322） | 激活码一次性使用，原子消费；按来源限流 90 次/10 分钟 | 匿名 + 同源 JSON；激活码须为激活用途、24 小时内、未使用，且成员处于 invited 状态，否则返回 422 "Invalid or expired code"（L289-316）；注意密码强度先于激活码校验 | 是（L41） | account.js:84 | `#/login/activate` |
| `POST /v1/auth/password/reset` | 用重置码设置新密码 | 同上 | 204；撤销该成员的全部会话（L325-328、L262-273） | 同上 | 重置码须为重置用途、15 分钟内，且成员在职，否则返回 422 | 是（L41） | account.js:84 | `#/login/reset` |

### 2.2 个人资料（中台 `DP/app/accounts.py`）

| 方法 路径 | 用途 | 关键请求字段（含限制） | 关键响应字段 | 并发与幂等 | 服务端权限校验 | 网关 | 现有前端 | 新设计路由 |
|---|---|---|---|---|---|---|---|---|
| `GET /v1/me` | 读本人资料 | 无 | `user_id, nickname, bio, revision, avatar_url`（有头像时为 `/v1/members/{user_id}/avatar`，否则为 null）、`role, login, org_code`；响应头 `ETag: "revision"`（L93-104）。**没有企业名称** | 只读 | 会话；成员在职 | 是（L40；ETag 会透传，L167） | account.js:220；移动端未用（移动端只调 `/v1/auth/session`） | `#/me`、`#/me/profile` |
| `PATCH /v1/me` | 修改昵称和简介 | `nickname` 1-40（去空格后不能为空）；`bio` ≤500，默认为 ""，**省略 bio 会把简介清空**（L23-25、L127）；If-Match | 资料对象（不含 role、login、org_code）和新的 ETag | 必须带 If-Match（`"N"` 或 `N`），缺失返回 428，过期返回 412（L44-48） | 会话 + CSRF + 写校验；只能改本人。已发布的观点、评论和通知保留发布时的昵称快照（`publication.py:286`；`activity.py:41`） | 是（L42） | account.js:125 | `#/me/profile` |
| `PUT /v1/me/avatar` | 上传头像 | 请求体为图片原始字节；Content-Type 必须恰好是 application/octet-stream（否则 415）；≤2,097,152 字节；PNG、JPEG 或 WebP 静态图，≤1200 万像素；If-Match | 资料对象（avatar_url 更新，revision+1）；服务端转成最长边 ≤384px 的 WebP，并去掉元数据（L199-211）；**不返回 ETag 头** | 必须带 If-Match（同上）；图片解码完成后才校验 If-Match | 会话 + CSRF + 写校验；格式不符返回 422 "Unsupported avatar"；超限返回 413 | 是（L43；上限见 1.3） | account.js:128-133 | `#/me/profile` |
| `DELETE /v1/me/avatar` | 删除头像 | If-Match | 资料对象（avatar_url 为 null，revision+1）（L214-217） | 必须带 If-Match | 会话 + CSRF + 写校验 | 是（L44） | account.js:135 | `#/me/profile` |
| `GET /v1/members/{user_id}/profile` | 读同企业在职成员的公开资料 | 路径参数 user_id | `user_id, nickname, bio, revision, avatar_url`（L86-90） | 只读 | 会话；目标须在同一组织且在职，否则 404 | 是（L40） | 未使用 | 将来的作者资料卡（需先补 G01 的 author_id） |
| `GET /v1/members/{user_id}/avatar` | 读成员头像 | 路径参数 user_id | image/webp 字节；没有头像时 404（L135-151） | 网关强制 no-store（L179），没有 ETag，无法缓存 | 会话；目标须在同一组织且在职 | 是（L40） | account.js:116-122（本人头像，URL 拼 `?v=revision`）；移动端未用 | `#/me`、`#/me/profile`；以后的观点作者头像 |

### 2.3 成员管理与审计（中台 `DP/app/accounts.py`）

| 方法 路径 | 用途 | 关键请求字段（含限制） | 关键响应字段 | 并发与幂等 | 服务端权限校验 | 网关 | 现有前端 | 新设计路由 |
|---|---|---|---|---|---|---|---|---|
| `GET /v1/admin/members` | 成员列表与搜索 | `query` ≤64（昵称或登录名的子串，不区分大小写）；`cursor`（上一页最后的 user_id）；`limit` 1-100，默认 50 | `items[]{user_id, login, nickname, role, status, revision}`、`next_cursor`；**按 user_id 排序**（L220-250） | 只读 | 会话 + 管理员；不需要近验 | 是（L40） | account.js:179；groups.mjs:65-75（选群组成员，limit=100，逐页拉全） | `#/me/admin/members`、`#/plaza/group/:id/edit`、`#/plaza/group/:id/log`（把 user_id 换成昵称） |
| `POST /v1/admin/members` | 新建成员（邀请） | `login` 须匹配 `^[a-z0-9][a-z0-9._-]{2,63}$`；`nickname` 1-40；`role` 为 admin 或 member，默认 member | 201 `{user_id, status:"invited", revision:1}`（L265-284）；之后还需签发激活码 | 没有 operation_id；login 重复返回 409 "Login already exists"。网络重试也会得到 409，前端应刷新列表确认是否已建成 | 会话 + CSRF + 管理员 + 近验；组织级锁 | 是（L41） | account.js:202 | `#/me/admin/members` |
| `PATCH /v1/admin/members/{user_id}` | 改角色、停用或恢复 | `role`（admin/member，可选）；`status`（active/disabled，可选）；`reason` 1-160，必填但**不入库**（见 G25）；If-Match 为成员的 revision | `{user_id, role, status, revision}`；对从未激活的成员设为 active 时，状态仍是 invited（L310-311） | 必须带 If-Match（`"N"` 或 `N`），缺失 428，过期 412；没有变化返回 409 "No change"；不能移除最后一位在职管理员（409） | 会话 + CSRF + 管理员 + 近验；目标须在同一组织（否则 404）；成功后撤销目标的全部会话和未用码（L330） | 是（L42） | account.js:175 | `#/me/admin/members` |
| `POST /v1/admin/members/{user_id}/tickets` | 签发激活码或重置码 | `purpose` 为 activate 或 reset | 201 `{ticket, purpose, expires_at}`；ticket 明文只返回这一次。激活码 24 小时有效，重置码 15 分钟（L362） | 每次签发都会作废该成员之前未用的码；非幂等 | 会话 + CSRF + 管理员 + 近验；激活码只能发给 invited 成员，重置码只能发给在职成员，且不能发给自己，否则返回 409（L342-346） | 是（L41） | account.js:163 | `#/me/admin/members` |
| `GET /v1/admin/audit-events` | 操作记录 | `action` ≤80（精确匹配）；`request_id`；`limit` 1-100，默认 50；`offset` 0-100000 | `items[]{id, created_at, actor_id, actor_kind, action, object_id, request_id, result}`；没有 next_cursor 和总数（L370-388） | 只读 | 会话 + 管理员（不需要近验）；只返回本组织的记录 | 是（L40） | account.js:208（limit=8） | `#/me/admin/audit` |

### 2.4 文章阅读与来源引用许可

| 方法 路径 | 用途 | 关键请求字段（含限制） | 关键响应字段 | 并发与幂等 | 服务端权限校验 | 网关 | 现有前端 | 新设计路由 |
|---|---|---|---|---|---|---|---|---|
| `GET /v1/contents` | 信息广场文章列表与搜索（中台） | `query`（代码没有设长度上限）；`platform`；`cursor`（文章 id）；`limit` 1-100，默认 30；`listen` | `items[]{id, platform, title, version, source_url, author_name, published_at, collected_at, display_time, body_preview(≤280), visible_chars, summary_*, reference_source_id, can_reference, listen…}`、`next_cursor`（`DP/app/contents.py:19-94`）。`enrich_page` 和 `add_preview_labels` 还会追加字段，**待核实**（不在本次范围，未逐一核对） | 只读 | 会话；文章可读 | 是（L46） | data.mjs:65；contents-api.mjs:161 | `#/` |
| `GET /v1/contents/{id}`、`GET /v1/contents/{id}/versions/{v}` | V1 正文（作为旧版回退，两个操作） | 路径参数 | `id, platform, author_name, version`、快照字段（title、body_text、source_url 等）、`summary_*`、`listen`、`paragraphs[]{id:"pN", text}`；正文不可见时 body_text 为空（`contents.py:97-123`） | 只读 | 会话；文章可读，否则 404 | 是（L46） | contents-api.mjs:176-177 | `#/a/:id`（回退） |
| `GET /v2/contents/{id}` | 阅读页正文（当前版本） | 路径参数 | ArticleDetail：`id, platform, version, title, author_name, published_at, published_precision, collected_at, display_time, source_url, body_text, body_chars, reading_minutes, image_count, video_count, ready_media_count, content_status, layout_source, source_preview?, cover, content_blocks[]`（`DP/app/article_detail.py:78-102`） | 只读 | 会话；文章可读 | 是（L45） | data.mjs:110-112 | `#/a/:id` |
| `GET /v2/contents/{id}/versions/{v}` | 指定版本的正文 | 路径参数 v ≥1 | 同上（`article_detail.py:216-219`） | 只读 | 会话；文章可读 | 是（L45） | data.mjs:110-112 | `#/a/:id`（固定版本、划线所在的原版本） |
| `GET /v2/contents/{id}/versions/{v}/media/{media_id}` | 文章中的图片和视频 | `variant` 为 original 或 thumbnail；可带 Range | 媒体流，状态码 200、206 或 416 | 只读媒体遇到 503 或连接中断时，网关重试一次（L151-165） | 会话；文章可读 | 是（L45） | reader-model.mjs:6,19-20；manual-panel.mjs:141 | `#/a/:id`、`#/` |
| `GET /v1/sources` | 列出可见来源（来源许可页可以借用） | `include_latest`（布尔） | **数组**，不是 items 对象：来源行（`id, scope, owner_id, display_label…`）及 `platform, handle, display_name, home_url, provider_id, enabled, last_success_at, last_run_status, last_run_id, content_count, subscribed`，可选 `latest_content{id,title,source_url}`；**不含任何引用许可字段**（`DP/app/sources.py:118-144`） | 只读；不分页 | 会话；企业来源和本人的私有来源 | 是（L40） | 移动端未用；`DP/app/web/sources.js`（/ui/ 来源页） | `#/me/admin/quotes` |
| `PUT /v1/sources/{source_id}/quote-permission` | 设置某来源的站内引用许可 | `allow_article`（布尔）；`max_excerpt` 0-12000（按码点计）；`basis` 1-500（授权依据） | `{status:"saved"}`，不回显许可内容（`DP/app/references.py:24-41`） | 没有 If-Match，后写覆盖。收紧许可时，立即撤销超出新范围的已有授权并清空快照（L34-40），已发布的引用卡随之失效，再放开也不会恢复 | 会话 + CSRF；来源须可见（否则 404）；企业来源须管理员（403）。**个人来源的所有者，即使是普通成员，也能设置**（`sources.py:24-35`） | 是（L34） | community.mjs:248-267（只对管理员显示，且只针对企业来源，L279） | `#/me/admin/quotes`；`#/a/:id` 文章评论区 |
| `GET /v1/community/articles/{content_id}/permissions` | 某篇文章可用于引用的来源及其许可（知识服务） | 路径参数 | `items[]{source_id, scope, name, allow_article, max_excerpt}`，企业来源排在前面。没设过许可的来源显示为 false/0，与「已关闭」无法区分；不含 basis 和更新时间（`discussion.py:47-59`；`community.py:19-25`） | 只读 | 会话；文章可读（否则 404）；只列企业来源和本人的私有来源 | 是（L64） | community.mjs:271、312 | `#/a/:id`（转发到广场、选句评论、文章评论）、`#/plaza/compose` |
| `POST /v1/sources/{source_id}/contents/{content_id}/references` | 直接签发引用授权（社区发布时服务端在内部调用同一逻辑） | `operation_id, version, reference_type`（article/highlight），`paragraph_id/start/end` | `{reference_id, snapshot}`（`references.py:67-71`） | 按签发人 + operation_id 唯一，内容不同返回 409 | 会话；来源须可见且有许可 | **否** | 无 | 不需要（发布流程已覆盖） |
| `GET /v1/references/{reference_id}/status` | 查询引用授权是否仍有效 | 路径参数 | `{reference_id, available}`（`references.py:160-174`） | 只读 | 会话；授权所属来源须在同一组织，否则 404 | 是（L35） | 未使用（社区响应不返回 reference_id，见 G35） | 无 |
| `DELETE /v1/references/{reference_id}` | 撤销引用授权 | 路径参数 | `{available:false}`；撤销授权并清空快照（`references.py:188-204`） | 可重复调用 | 会话 + CSRF；须为签发人本人，或企业来源的管理员，否则 404 | 是（L36） | 未使用；撤销观点里的引用应改用 `DELETE …/citation` | 无 |

### 2.5 个人知识：收藏、收藏夹、划线、笔记、锚点、个人 Bot

以下接口全部按「本人」隔离（见 1.2），写入都经过写校验，If-Match 只接受 `"N"`。所在文件：`reads.py`、`writes.py`、`personal_bot.py`；锚点相关在 `DP/app/knowledge_access.py` 和 `DP/app/anchors.py`。

| 方法 路径 | 用途 | 关键请求字段（含限制） | 关键响应字段 | 并发与幂等 | 服务端权限校验 | 网关 | 现有前端 | 新设计路由 |
|---|---|---|---|---|---|---|---|---|
| `GET /v1/knowledge/articles/{content_id}/state?version=` | 阅读页一次取回本篇的划线、笔记和收藏 | `version` 必填，1-2147483647 | `content_id, version, latest, can_select`；`highlights[]`（划线行，加上在该版本上的定位：`status` 为 resolved/ambiguous/missing/restricted/invalid，以及 `ranges, can_relink, quote, target_version, title, author`）；`notes[]`；`bookmark` 或 null（`reads.py:46-76`） | 只读，单条 SQL 取一致快照 | 会话 + 本人；该版本文章可读，否则 404 | 是（L67） | knowledge.mjs:106 | `#/a/:id`（本篇记录、划线渲染、收藏状态） |
| `GET /v1/knowledge/folders` | 收藏夹列表 | 无 | `items[]{id, name, sort_order, revision, created_at, updated_at}`，按 sort_order、创建时间排序；不分页，**不含篇数**（`reads.py:79-84`） | 只读 | 会话 + 本人 | 是（L67） | knowledge.mjs:395、431 | `#/me/saves`、`#/a/:id`（收藏夹选择） |
| `POST /v1/knowledge/folders` | 新建收藏夹 | `name` 1-48（去空格后非空、不含 NUL）；`sort_order` 0-100000，默认 0；`operation_id` 必填 | 201，返回收藏夹 | operation_id 幂等；同名（忽略大小写和首尾空格，`001_private_reading.sql:12`）返回 409 "Folder name or linked resource conflict" | 会话 + CSRF + 写校验 + 本人 | 是（L68） | knowledge.mjs:379 | `#/me/saves`、`#/a/:id` |
| `PATCH /v1/knowledge/folders/{id}` | 重命名或调整排序 | `name` 必填，1-48；`sort_order` 可选，省略则保持原值 | 收藏夹（revision+1） | 必须带 If-Match，缺失 428，过期 412；重名 409 | 本人（否则 404） | 是（L70） | knowledge.mjs:378 | `#/me/saves` |
| `DELETE /v1/knowledge/folders/{id}` | 删除收藏夹 | 无 | 204；夹内收藏全部移到「未分类」，每条收藏的 revision 都会变（`writes.py:250-260`） | 必须带 If-Match | 本人 | 是（L71） | knowledge.mjs:386 | `#/me/saves` |
| `GET /v1/knowledge/bookmarks` | 文章收藏列表 | `content_id`；`folder_id`（须为本人的收藏夹，否则 404）；`unfiled=true`；`cursor`（上一页最后的 content_id）；`limit` 1-50 | `items[]{content_id, folder_id, revision, created_at, updated_at, title, author, latest}`、`next_cursor`；按更新时间倒序；文章已不可见的条目会被滤掉；没有关键词、总数、平台和封面（`reads.py:125-173`） | 只读 | 本人；逐条复核文章是否可见 | 是（L67） | knowledge.mjs:477 | `#/me/saves`（文章） |
| `PUT /v1/knowledge/bookmarks/{content_id}` | 收藏文章，或移到某个收藏夹 | `folder_id` 为 UUID 或 null | 收藏行 | 首次收藏**不要**带 If-Match，否则返回 412 "Bookmark no longer exists"；移动到其他收藏夹须带当前 revision（428/412）；收藏夹没变时直接返回原记录 | 本人；文章可读（否则 404）；收藏夹须为本人所有（否则 404） | 是（L72） | knowledge.mjs:409 | `#/a/:id`（收藏、收藏夹选择）、`#/me/saves` |
| `DELETE /v1/knowledge/bookmarks/{content_id}` | 取消收藏文章 | 无 | 204；划线和笔记不受影响 | 必须带 If-Match | 本人 | 是（L71） | knowledge.mjs:412 | `#/a/:id`、`#/me/saves` |
| `GET /v1/knowledge/highlights` | 我的划线列表 | `content_id`；`color`（yellow/green/blue/pink）；`cursor`（划线 id）；`limit` 1-50 | `items[]`：划线行，加上在最新版本上的定位（status、ranges、quote、title、author）；`next_cursor`；没有关键词和总数 | 只读 | 本人；逐条复核文章是否可见 | 是（L67） | knowledge.mjs:477 | `#/me/highlights` |
| `POST /v1/knowledge/articles/{content_id}/highlights` | 新建划线，可同时附笔记 | `version`；`segments` 1-100 段，每段含 `paragraph_id`（形如 p1）、`start`、`end`、`selected_text`（必填，≤20000）、`prefix/suffix`（≤200）。各段须为连续段落，选区总长 ≤20000（`knowledge_access.py:109-159`）。`color` 默认 yellow；`note` 可选，≤10000；`operation_id` 必填 | 201，返回划线行 | operation_id 幂等：同号改内容返回 409；已删除的划线重放返回 404，不会复活 | 本人；该版本文章可读（否则 404）；正文不可读返回 403 "No authorized text"；选区与原文不符返回 422 | 是（L68） | knowledge.mjs:219 | `#/a/:id`（选中文字菜单） |
| `GET /v1/knowledge/highlights/{id}` | 单条划线详情 | 路径参数 | 划线（按最新版本定位）和 `notes[]`（`reads.py:101-113`） | 只读 | 本人；文章不可见时返回 404 | 是（L67） | 未使用 | `#/a/:id`（划线详情）、`#/me/highlights` |
| `PATCH /v1/knowledge/highlights/{id}` | 改划线颜色 | `color` | 划线行（revision+1） | 必须带 If-Match | 本人；文章可读 | 是（L70） | knowledge.mjs:326 | `#/a/:id`（划线详情）、`#/me/highlights` |
| `DELETE /v1/knowledge/highlights/{id}?notes=` | 删除划线 | `notes` 为 detach（默认，保留笔记并解除关联）或 delete（一并删除关联笔记） | 204 | 必须带 If-Match | 本人 | 是（L71） | knowledge.mjs:333 | `#/a/:id`、`#/me/highlights` |
| `POST /v1/knowledge/highlights/{id}/anchors` | 重新关联划线的位置 | `version`；`segments`（同新建划线）；`operation_id`；`reason` 为 edit 或 relink，默认 relink | 划线行（anchor_no+1，revision+1） | 先判断是否重放，重放直接返回当前行；不是重放才校验 If-Match（必须带） | 本人；文章可读；选区校验同新建划线 | 是（L68） | knowledge.mjs:218 | `#/a/:id`（划线详情 → 重新关联） |
| `GET /v1/knowledge/highlights/{id}/anchors` | 划线位置的关联历史 | 路径参数 | `items[]{anchor_no, reason, version, created_at}`，倒序；不返回旧版本原文（`reads.py:87-98`） | 只读 | 本人；文章可读 | 是（L67） | 未使用 | `#/a/:id`（划线详情 · 关联历史） |
| `GET /v1/knowledge/notes` | 我的笔记列表 | `content_id`；`cursor`（笔记 id）；`limit` 1-50 | `items[]{id, content_id, content_version, highlight_id, body, revision, created_at, updated_at, title, author, latest}`、`next_cursor` | 只读 | 本人；逐条复核文章是否可见 | 是（L67） | knowledge.mjs:477 | `#/me/notes` |
| `POST /v1/knowledge/notes` | 新建笔记 | `content_id`；`content_version`；`highlight_id`（可选，须是本人在同一篇文章上的划线，否则 404）；`body` 1-10000；`operation_id` | 201，返回笔记 | operation_id 幂等 | 本人；该版本文章可读 | 是（L68） | knowledge.mjs:355 | `#/a/:id`（本篇记录、划线详情） |
| `GET /v1/knowledge/notes/{id}` | 单条笔记 | 路径参数 | 笔记（`reads.py:116-122`） | 只读 | 本人；文章可读 | 是（L67） | 未使用 | `#/me/notes` |
| `PATCH /v1/knowledge/notes/{id}` | 编辑笔记 | `body` 1-10000 | 笔记（revision+1） | 必须带 If-Match | 本人；文章可读 | 是（L70） | knowledge.mjs:354 | `#/a/:id`、`#/me/notes` |
| `DELETE /v1/knowledge/notes/{id}` | 删除笔记 | 无 | 204；划线保留 | 必须带 If-Match | 本人 | 是（L71） | knowledge.mjs:362 | `#/a/:id`、`#/me/notes` |
| `POST /v2/contents/{content_id}/anchors/resolve-batch` | 在指定版本上批量定位选区（知识服务挂载的中台模块） | `target_version`；`selections` 1-100 项，每项含 `original_version`、`segments`（1-100 段）、`key`（≤80）；涉及的版本数 ≤32，否则 422（`knowledge_access.py:236-253`） | `{version, items[]{key, status, ranges, segments, can_relink}}` | 只读，但因为是 POST，需要 CSRF | 会话；目标版本文章可读，否则 404 | 是（L69；请求体上限 524,288 字节） | 未使用 | `#/a/:id`（切换版本时批量定位） |
| `POST /v1/contents/{content_id}/anchors/resolve` | V1 单段定位（中台） | `original_version, paragraph_id, start`；`selected_text` 1-20000；`prefix/suffix` ≤200；`target_version` 可选（`DP/app/anchors.py:14-21`） | `content_id, version, source_url` 和定位结果（`anchors.py:40-51`） | 只读（POST） | 会话 + CSRF；文章可读 | 是（L38） | 未使用 | 无（已被 V2 取代） |
| `GET /v1/knowledge/bot/permissions` | 读个人 Bot 的检索授权 | 无 | `{scopes[], expires_at}`；默认没有授权（`personal_bot.py:47-51`） | 只读 | 本人 | 是（L56） | activity.mjs:204 | `#/me/settings` |
| `PUT /v1/knowledge/bot/permissions` | 设置或撤销 Bot 检索授权 | `scopes` 取自 bookmarks/notes/highlights/history/likes/saves/posts/comments，最多 8 项；`hours` 1-168，默认 24；空数组表示立即撤销 | 同上；写一条 Bot 审计 | 整体替换，没有 If-Match | 本人 + CSRF + 写校验 | 是（L57） | activity.mjs:212（固定 24 小时） | `#/me/settings` |
| `POST /v1/knowledge/bot/search` | 个人 Bot 只读检索 | `resource`（上述 8 种之一）；`query` 1-100；`cursor` ≤40（likes、saves、history 为整数，其余为 UUID，格式不对返回 422） | `items[]`：`id/target/target_id/content_id/post_id/version/content_version/latest` 中非空的字段，加 `snippet`；`next_cursor`（字符串）。每次只扫描一页 30 条再过滤，可能返回 0 条但仍有 next_cursor（`personal_bot.py:70-125`） | 每次调用写一条 Bot 审计 | 本人 + CSRF；该资源须在有效授权内，否则返回 403 并记录拒绝 | 是（L58） | 未使用 | 不建议用作资料库搜索（见 G10） |

### 2.6 阅读历史与进度（`reading.py`）

| 方法 路径 | 用途 | 关键请求字段（含限制） | 关键响应字段 | 并发与幂等 | 服务端权限校验 | 网关 | 现有前端 | 新设计路由 |
|---|---|---|---|---|---|---|---|---|
| `POST /v1/knowledge/articles/{content_id}/opens` | 记录一次真实的打开 | `operation_id`；`version` >0 | 阅读记录 `content_id, opened_version, opened_at, visit, visits, version, paragraph_id, fraction, progress, saved_at, revision` | operation_id 幂等，重放不增加次数；记录已被清除后再重放返回 409 "Cleared visit"（L39-58） | 本人；该版本文章可读 | 是（L58） | reading-progress.mjs:106 | `#/a/:id` |
| `GET /v1/knowledge/articles/{content_id}/progress` | 读阅读进度 | 无 | 阅读记录；没有记录时返回 `{content_id, revision:0, progress:0}`（L61-68） | 只读 | 本人；文章可读（否则 404） | 是（L56） | reading-progress.mjs:71 | `#/a/:id`（续读提示）、`#/me/history` |
| `PUT /v1/knowledge/articles/{content_id}/progress` | 保存阅读位置 | `version`；`paragraph_id`（可选，须存在于该版本，否则 422）；`fraction` 0-10000；`progress` 0-10000（万分比） | 阅读记录（revision 取自全局序列） | 必须带 If-Match；没有阅读记录时返回 412 "Visit no longer exists"，所以要先调用 opens | 本人；该版本文章可读 | 是（L57） | reading-progress.mjs:65（keepalive）、68-83（412 后读取对端进度） | `#/a/:id` |
| `DELETE /v1/knowledge/articles/{content_id}/progress` | 重置阅读进度 | 无 | 204；只清进度，保留打开记录（L101-116） | 必须带 If-Match | 本人 | 是（L59） | activity.mjs:122 | `#/me/history` |
| `GET /v1/knowledge/history` | 阅读历史 | `cursor`（visit，整数）；`limit` 1-50 | `items[]`（阅读记录，加 `title, author, latest`）、`next_cursor`，以及 `through`（本页第一条的 visit；清空全部历史时用第一页的值）（L119-139） | 只读 | 本人；逐条复核文章是否可见 | 是（L56） | activity.mjs:104-143 | `#/me/history` |
| `DELETE /v1/knowledge/history/{content_id}?through=` | 移除一条历史 | `through` 必填，取列表中该条的 visit | `{changed}`。只清除 visit ≤ through 的那次记录，之后在其他设备重新打开的记录会保留；**不清进度**（L142-157） | 用 through 水位防止误删并发打开 | 本人 + CSRF | 是（L59） | activity.mjs:126 | `#/me/history` |
| `POST /v1/knowledge/history/clear` | 清空历史 | `through` | `{changed}`；清除水位及之前的全部打开记录，保留进度（L160-163） | 同上 | 本人 + CSRF | 是（L58） | activity.mjs:138 | `#/me/history` |

### 2.7 企业广场：观点、评论、回复、引用、撤回、删除、仅撤销引用、管理员下架、发布预览与确认

**观点项与评论项的字段**（`discussion.py:172-207`）：所有条目都有 `id, thread_id, status, parent_id, group_id, created_at`。已发布的条目还有 `liked, saved, like_count, kind, body, author（发布时的昵称快照）, mine, citation`；观点另有 `comment_count, has_image`（按热门排序时另有 `score`），评论另有 `content_version, post_id, content_id`。**作者只有昵称，没有 author_id，也没有头像地址**（见 G01）。评论被撤回、删除或下架后，在列表里只保留前 6 个字段（墓碑）；观点被移除后直接返回 404。

**引用卡 citation**（`discussion.py:114-169`）：没有引用时为 null；失效时为 `{state:"unavailable"}`。引用观点时为 `{state:"available", kind:"post", post_id, body, author, published_at}`。引用文章或选句时为 `{state:"available", kind:"article" 或 "highlight", title, author, version, can_read}`，可读时另有 `content_id, source_url`；选句另有 `quoted_text`，可读时还有 `segments`。**没有平台、来源名称和封面**（见 G02）。

**可见性**：企业公开的内容全员可见；群组内容见 1.2 的「群组可见」；观点下的评论继承观点的群组；文章评论还要求文章可读。

| 方法 路径 | 用途 | 关键请求字段（含限制） | 关键响应字段 | 并发与幂等 | 服务端权限校验 | 网关 | 现有前端 | 新设计路由 |
|---|---|---|---|---|---|---|---|---|
| `POST /v1/community/publication-previews` | 发布预览（观点，以及需要预览的文章评论） | `body` 1-5000（去空格后非空，不含 NUL）；`kind` 为 original/quote_article/quote_highlight/quote_post/selection_comment/text；`audience` 为 organization 或 group（默认 organization；选 group 时 `group_id` 必填）。各 kind 必须恰好提供这些字段：text 为 content_id、version；quote_post 为 quoted_post_id；quote_article 为 content_id、version、source_id；quote_highlight 在 quote_article 基础上再加 highlight_id、highlight_revision；selection_comment 为 content_id、version、source_id、segments（1-100 段，selected_text 必填）。`image` 只有 original 可以带，为 Base64，≤1,600,000 字符。不接受 operation_id（422）（`publication.py:42-86`） | `kind, body, citation`（服务端生成的引用卡）、`group_id, group_name, audience`（group/article_readers/organization）、`has_image, preview_token, expires_at`（L239-253）；不返回处理后的图片 | 不写库，不签发授权；令牌有效 300 秒 | 会话 + CSRF + 写校验。群组须已加入且未归档（否则 404，管理员也一样）。quote_post：被引观点须可见；群组观点只能在同一群组内引用，否则 403。引用文章或选句：来源须在 permissions 列表里（否则 404）、须已设许可（否则 403）；整篇引用须允许整篇转发（403）；选句长度不能超过 max_excerpt（403）；正文须可读。quote_highlight：须为本人划线（404）、revision 一致（412）、能在目标版本上定位（否则 409 "Resolve this selection first"）。图片须 ≤800 万像素、非动图，转成 JPEG 后 ≤1.5MB，否则 422 | 是（L65；请求体上限 1,800,000 字节） | community.mjs:218-219、344 | `#/plaza/compose`；`#/a/:id`（转发到广场、选句评论） |
| `POST /v1/community/posts` | 确认发布观点 | 字段同预览，另加必填的 `operation_id` 和 `preview_token`；kind 只能是 original 或 quote_*（text 和 selection_comment 返回 422 "Invalid destination"）；图片须与预览时完全一致，再传一次 | 201，返回观点项 | operation_id 幂等（见 1.5）；缺令牌返回 428，令牌过期或内容有变化返回 409 | 同预览；确认时重新校验并签发引用授权；昵称取发布时的快照 | 是（L65） | community.mjs:224、350 | `#/plaza/compose` |
| `GET /v1/community/posts?mine=&cursor=&limit=` | 最新观点（全部可见范围），或本人的发布 | `mine`（布尔）；`cursor`（观点 id）；`limit` 1-50。**没有群组、范围、类型或日期参数** | `items[]` 观点项、`next_cursor`；按发布时间倒序（`community.py:42-56`） | 只读 | 会话；只返回本人可见的已发布观点（企业公开的，加上已加入群组的） | 是（L64） | community.mjs:429-435 | `#/plaza`（全部可见）、`#/me/activity`（我的发布） |
| `GET /v1/community/posts/{post_id}` | 观点详情 | 路径参数 | 观点项（`community.py:199-203`） | 只读 | 须已发布且可见，否则 404 | 是（L64） | community.mjs:241-242 | `#/plaza/post/:id` |
| `GET /v1/community/posts/{post_id}/image` | 观点图片 | 路径参数 | image/jpeg（`community.py:81-91`） | 只读；无法缓存（L179） | 观点须可见，否则 404 | 是（L64） | community.mjs:166 | `#/plaza`、`#/plaza/post/:id` |
| `GET /v1/community/posts/{post_id}/comments` | 观点下的讨论 | `cursor`（评论 id）；`limit` 1-50 | 讨论内的全部评论，**含回复**，平铺返回，按 parent_id 组成树，按时间正序；被移除的评论保留墓碑（`community.py:126-144`） | 只读 | 观点须已发布且可见，否则 404 | 是（L64） | community.mjs:242 | `#/plaza/post/:id` |
| `POST /v1/community/posts/{post_id}/comments` | 评论观点 | `body` 1-5000；`operation_id`；不接受其他字段（Reply 模型） | 201，返回评论项 | operation_id 幂等；不需要预览 | 观点须已发布且可见；评论自动继承观点的群组；通知观点作者（comment） | 是（L65） | community.mjs:200-232（评论编辑器）、243 | `#/plaza/post/:id` |
| `GET /v1/community/articles/{content_id}/comments?version=` | 文章评论 | `version`（可选，只看某个版本）；`cursor`；`limit` | 文章评论（含回复，平铺，正序）；还没有讨论时返回空列表（`community.py:94-116`） | 只读 | 文章可读（否则 404）；群组评论只有该群成员能看到 | 是（L64） | community.mjs:271 | `#/a/:id`（文章评论） |
| `POST /v1/community/articles/{content_id}/comments` | 发表文章评论或选句见解 | kind 只能是 text（`content_id` 须与路径一致，另需 `version`）或 selection_comment（另需 source_id 和 segments）；可选 audience=group 加 group_id；`operation_id` 必填。`preview_token` 对选句评论和群组评论必填，企业可见的纯文字评论可以不带（`publication.py:277-283`） | 201，返回评论项（选句评论带引用卡） | operation_id 幂等；预览规则同发布观点 | 该版本文章可读；引用规则同预览；顶层的文章评论不产生通知 | 是（L65） | community.mjs:200-232（文字评论，其中 L217-224 为群组评论的预览）、344-350（选句评论） | `#/a/:id`（文章评论、选中文字菜单 · 选句见解） |
| `GET /v1/community/articles/{content_id}/related-posts` | 引用了本文的观点 | `cursor`；`limit` | 引用仍然有效的观点；先分页后过滤，一页可能不足 limit（`community.py:59-78`） | 只读 | 文章可读 | 是（L64） | community.mjs:287 | `#/a/:id`（相关观点） |
| `GET /v1/community/comments` | 我的评论和回复 | `cursor`；`limit` | 本人已发布、且所在观点或文章仍然可见的评论，倒序（`community.py:154-170`） | 只读 | 本人 | 是（L64） | community.mjs:429、441 | `#/me/activity`（评论回复） |
| `GET /v1/community/comments/{comment_id}` | 单条评论 | 路径参数 | 评论项，可能是墓碑 | 只读 | 所在讨论须可见，否则 404 | 是（L64） | activity.mjs:89 | `#/me/inbox`（点开消息）、`#/plaza/post/:id` |
| `GET /v1/community/comments/{comment_id}/replies` | 某条评论的直接回复 | `cursor`；`limit` | 回复列表，正序；父评论已移除时仍能列出（`community.py:173-189`） | 只读 | 讨论须可见 | 是（L64） | 未使用 | `#/plaza/post/:id`（展开回复） |
| `POST /v1/community/comments/{comment_id}/replies` | 回复评论 | `body` 1-5000；`operation_id` | 201，返回评论项 | operation_id 幂等 | 父评论须仍为已发布状态，否则 409 "This comment was removed"；继承讨论、群组和文章版本；通知父评论的作者（reply） | 是（L65） | community.mjs:192 | `#/plaza/post/:id`、`#/a/:id` |
| `POST /v1/community/{target}/{id}/withdraw`（target 为 posts 或 comments） | 撤回 | 无请求体 | 204。清空正文，状态改为 withdrawn，撤销本条的引用授权。撤回观点还会删除图片，并让引用它的其他观点的引用卡失效。不可恢复（`publication.py:342-391`） | 已移除的条目再次调用不起作用，仍返回 204 | 只限作者本人，否则 404 "Not your publication" | 是（L65） | community.mjs:133-145 | `#/plaza/post/:id`、`#/me/activity` |
| `DELETE /v1/community/{target}/{id}`（target 为 posts 或 comments） | 删除 | 无 | 204；效果与撤回相同，只是状态记为 deleted | 同上 | 只限作者本人 | 是（L66） | community.mjs:146 | `#/plaza/post/:id`、`#/me/activity` |
| `DELETE /v1/community/{target}/{id}/citation`（target 为 posts 或 comments） | 仅撤销引用 | 无 | 204；本条的引用卡变为不可用，授权被撤销，正文和讨论保留；没有有效引用时什么也不做（`publication.py:360-378`） | 重复调用不起作用 | 只限作者本人 | 是（L66） | community.mjs:144 | `#/plaza/post/:id` |
| `POST /v1/community/{target}/{id}/hide`（target 为 posts 或 comments） | 管理员直接下架 | 无请求体，**没有原因字段** | 204；清空正文和图片，撤销该条的授权，状态改为 hidden，记一条社区事件。不可恢复 | 重复调用不起作用 | 管理员（否则 403 "Administrator required"）；目标须对该管理员可见，未加入的群组里的内容返回 404 | 是（L65） | community.mjs:148 | `#/plaza/post/:id`、`#/me/admin/reports` |

### 2.8 互动：赞、收藏、消息与未读、搜索与热门、举报与举报处理（`engagement.py`）

| 方法 路径 | 用途 | 关键请求字段（含限制） | 关键响应字段 | 并发与幂等 | 服务端权限校验 | 网关 | 现有前端 | 新设计路由 |
|---|---|---|---|---|---|---|---|---|
| `PUT /v1/community/{target}/{id}/like`（target 为 posts、comments 或 articles） | 点赞 | 无请求体 | `{liked, saved, like_count}` | 设定目标状态，重复调用幂等；首次点赞通知作者（不通知自己；文章没有作者）（L47-67） | 会话 + CSRF + 写校验；观点或评论须已发布且可见（否则 404）；文章须可读 | 是（L63） | activity.mjs:40-63（L46） | `#/plaza`、`#/plaza/post/:id`、`#/a/:id` |
| `DELETE /v1/community/{target}/{id}/like` | 取消点赞 | 无 | 同上 | 幂等；已发出的通知不删除，但通知列表只显示点赞仍然有效的通知（`activity.py:26-27`） | 同上 | 是（L63） | activity.mjs:46、132 | 同上，另加 `#/me/activity` |
| `PUT /v1/community/{target}/{id}/save`（target 为 posts 或 comments） | 收藏观点或评论 | 无 | `{liked, saved, like_count}`；对文章返回 422 "Use article bookmarks"（网关也没有放行文章的 save） | 幂等 | 同点赞 | 是（L63，只放行 posts 和 comments） | activity.mjs:46 | `#/plaza/post/:id`、`#/me/saves` |
| `DELETE /v1/community/{target}/{id}/save` | 取消收藏讨论 | 无 | 同上 | 幂等 | 同点赞 | 是（L63） | activity.mjs:46、132 | `#/me/saves` |
| `GET /v1/community/articles/{content_id}/reactions` | 文章的点赞数和本人状态 | 无 | `{liked, saved, like_count}`；文章的 saved 恒为 false，文章收藏状态看 state 接口里的 bookmark | 只读 | 文章可读 | 是（L60） | community.mjs:271 | `#/a/:id` |
| `GET /v1/community/me/likes` | 我赞过的 | `cursor`（seq，整数）；`limit` 1-50 | `items[]{target, target_id, post_id, content_id, version, author, excerpt(≤240), seq, created_at}`、`next_cursor`；只列目标仍然可见的（`activity.py:86-96`） | 只读 | 本人 | 是（L60） | activity.mjs:104-106 | `#/me/activity`（赞过） |
| `GET /v1/community/me/saves` | 我收藏的观点和评论 | 同上 | 同上 | 只读 | 本人 | 是（L60） | activity.mjs:104-106 | `#/me/saves`（讨论） |
| `GET /v1/community/notifications` | 消息列表 | `unread_only`；`replies_only`；`cursor`（seq）；`limit` | `items[]{target, target_id, post_id, content_id, version, author, excerpt, seq, actor_name, kind, created_at, read_at}`，kind 只有 like、reply、comment、quote；`next_cursor`。只返回仍能送达的消息：目标可见、点赞未取消、被回复的评论未移除、引用未撤销（L120-138；`activity.py:25-32`） | 只读 | 本人（接收人） | 是（L60） | activity.mjs:145-174（L148） | `#/me/inbox` |
| `GET /v1/community/notifications/unread-count` | 未读数 | 无 | `{unread, replies}` | 只读 | 本人 | 是（L60） | activity.mjs:27-39 | `#/me` 角标、底部导航 |
| `PUT /v1/community/notifications/{seq}/read` | 标记一条已读 | 路径参数 seq | `{changed}`（0 或 1） | 幂等 | 本人；消息已不能送达时返回 404 | 是（L62） | activity.mjs:158 | `#/me/inbox` |
| `POST /v1/community/notifications/read-through` | 标记一批已读 | `ids` 为 1-100 个 seq | `{changed}`；只标记传入的这些，新到的仍为未读 | 任一 id 不能送达，整批返回 404 | 本人 + CSRF | 是（L61） | activity.mjs:168（每 100 条一批） | `#/me/inbox` |
| `POST /v1/community/search` | 热门、搜索与范围筛选 | `query` ≤120，默认空串表示全部。匹配方式为不区分大小写的子串匹配，范围包括观点正文、作者昵称和讨论里已发布评论的正文。`order` 为 recent 或 hot；`group_id` 与 `organization_only` 不能同时使用（422 "Ambiguous audience"）；`cursor`（观点 id）；`limit` 1-50 | `items[]` 观点项（含 `score`）、`next_cursor`（L183-234） | 只读，但因为是 POST 需要 CSRF，每次调用还会产生一条审计 | 会话；group_id 须已加入（否则 404）。热门分：近 7 天内，每位非作者参与者对每条观点只计一次最高权重（点赞 1、评论 2、引用 3），再求和 | 是（L61） | community.mjs:403-418（L412-413） | `#/plaza`（热门前三用 order=hot 加 limit=3；范围切换）、`#/plaza/hot`、`#/plaza/search`、`#/plaza/group/:id` |
| `POST /v1/community/reports` | 举报 | `target` 为 posts 或 comments；`target_id`；`reason` 1-500 | 201 `{id, status:"pending"}` | 同一人对同一目标只保留一条待处理举报，重复提交返回已有的那条 | 会话 + CSRF；目标须已发布且可见（否则 404）；举报自己的内容返回 422 "Use withdrawal" | 是（L61） | activity.mjs:64-72 | `#/plaza/post/:id` |
| `GET /v1/community/reports?closed=&cursor=&limit=` | 举报队列 | `closed`（布尔）；`cursor`（举报 id）；`limit` | `items[]{id, reason, created_at, status, reviewed_at, reviewer(user_id), decision(处理理由), target, target_id, post_id, content_id, version, author, excerpt}`、`next_cursor`；不返回举报人；目标已不可见时摘要字段为空（L274-294） | 只读 | 管理员（否则 403）；只能看到目标对该管理员可见的举报（群组内容见 G23） | 是（L60） | activity.mjs:175-189 | `#/me/admin/reports` |
| `POST /v1/community/reports/{report_id}/resolve` | 处理举报 | `action` 为 dismiss 或 hide；`reason` 1-500 | `{status}`，取值为 dismissed、hidden 或 unavailable（目标已不可见时）；hide 走与直接下架相同的流程（L297-322） | 只能处理一次，再次处理返回 409 "Already reviewed"；只处理这一条，同一目标的其他待处理举报不会一并处理 | 管理员 + CSRF（不需要近验） | 是（L61） | activity.mjs:190-201（L198） | `#/me/admin/reports` |

### 2.9 群组（`groups.py`）

| 方法 路径 | 用途 | 关键请求字段（含限制） | 关键响应字段 | 并发与幂等 | 服务端权限校验 | 网关 | 现有前端 | 新设计路由 |
|---|---|---|---|---|---|---|---|---|
| `GET /v1/community/groups?manage=` | 群组列表 | `manage`（布尔，只有管理员能用，否则 403） | `items[]{id, name, revision, archived_at, joined}`。普通成员只看到已加入且未归档的群组；`manage=true` 列出全部，包括已归档的。**没有成员数**（L102-116） | 只读 | 会话 | 是（L52） | groups.mjs:30、78 | `#/plaza/groups`、`#/plaza`（范围切换）、`#/plaza/compose`（选择受众）、`#/plaza/group/:id` |
| `GET /v1/community/groups/{group_id}` | 群组详情：名单和变更记录 | 路径参数 | `id, name, revision, archived_at, joined`；`members[]`（只有 user_id）；`events[]`，只有最近 50 条，字段为 `actor_id, action, subject_id, revision, created_at`，action 取值 created、renamed、added、removed、left、archived（L119-132） | 只读 | **只有管理员**（否则 403）；普通成员没有群组详情接口 | 是（L52） | groups.mjs:116 | `#/plaza/group/:id/edit`、`#/plaza/group/:id/log` |
| `POST /v1/community/groups` | 新建群组 | `name` 1-48（不含控制字符，去空格）；`members` 最多 500 个不重复的 user_id，必须全部是本企业在职成员（否则 422）；`operation_id` | 201 `{id, name, revision, archived_at, joined}` | operation_id 幂等（见 1.5）。与未归档的群组重名（不区分大小写，`004_groups.sql:11`）返回 409，但提示文字是 "Folder name or linked resource conflict"（`store.py:44-45`） | 管理员 + CSRF（不需要近验）；创建者不会自动加入 | 是（L53） | groups.mjs:166 | `#/plaza/group/:id/edit`（新建） |
| `PUT /v1/community/groups/{group_id}` | 改名，或整体替换名单 | `name`；`members`（完整名单） | 群组摘要；名称和名单都没变时原样返回，revision 不变 | 必须带 If-Match `"N"`，缺失 428，过期 412；已归档返回 409 "Group archived" | 管理员；名单里只要有一个非在职成员，整次保存返回 422 | 是（L54） | groups.mjs:165、168-170 | `#/plaza/group/:id/edit` |
| `DELETE /v1/community/groups/{group_id}/membership` | 本人退出群组 | 无 | 204；revision+1，记一条 left 事件 | 必须带 If-Match（群组的 revision，可从列表接口取得） | 本人须已加入，且群组未归档（否则 404） | 是（L55） | groups.mjs:100-106 | `#/plaza/group/:id` |
| `POST /v1/community/groups/{group_id}/archive` | 归档群组 | 无 | 204；移除全部成员，群组内容对所有人不可见，不可恢复 | 必须带 If-Match；已归档返回 409 | 管理员 + CSRF | 是（L53） | groups.mjs:107-113 | `#/plaza/group/:id/edit` |

## 3. 覆盖差异

### 3.1 服务端有但网关未放行

| 接口 | 所在服务与位置 | 影响 | 建议 |
|---|---|---|---|
| `POST /v1/sources/{source_id}/contents/{content_id}/references` | 中台 `references.py:67-71` | 无。社区发布时服务端在事务内签发授权（`publication.py:224-231`） | 保持不放行 |
| `PUT /v1/community/articles/{id}/save` | 知识服务的路由允许 articles（`engagement.py:82-85`），但总是返回 422 | 无。文章收藏走 `PUT /v1/knowledge/bookmarks/{id}` | 保持现状 |
| `GET /health`（两个服务） | — | 无 | 只供运维使用 |
| `POST /v1/promotions/{request_id}/{decision}`、`GET /v1/sources/{source_id}/events`、`POST /v1/contents/{content_id}/verify` | 中台 `sources.py:215`、`events.py:14`、`wechat_verification.py:76` | 与本清单的页面无关（来源推广审批、采集事件、公众号核验） | 范围外 |

### 3.2 网关放行但前端未使用

「前端」指移动端 `web/mobile/` 和中台 `account.js`、`sources.js` 页面。

| 接口 | 网关 | 说明 |
|---|---|---|
| `GET /v1/members/{user_id}/profile` | L40 | 观点和评论没有 author_id，无法用来展示作者资料（G01） |
| `GET /v1/references/{id}/status`、`DELETE /v1/references/{id}` | L35-36 | 社区响应不返回 reference_id，前端拿不到参数（G35） |
| `POST /v1/contents/{id}/anchors/resolve` | L38 | V1 单段定位；state 接口已在服务端完成定位 |
| `POST /v2/contents/{id}/anchors/resolve-batch` | L69 | 可用于切换文章版本时批量定位划线 |
| `GET /v1/knowledge/highlights/{id}`、`GET /v1/knowledge/highlights/{id}/anchors`、`GET /v1/knowledge/notes/{id}` | L67 | 新设计的「划线详情」「笔记详情」可以直接用 |
| `POST /v1/knowledge/bot/search` | L58 | Bot 检索边界，前端还没接 |
| `GET /v1/community/comments/{id}/replies` | L64 | 现在用平铺的讨论列表在前端组树 |

另外，**移动端从不直接调用**身份和资料类接口：只调用了 `GET /v1/auth/session`，`GET/PATCH /v1/me`、头像、设备、退出、改密、激活、重置、近验、成员管理和审计都只有 `account.js` 在用。`GET /v1/sources` 只有 `sources.js` 在用。新设计把这些页面搬进移动端时，需要重新接入。

### 3.3 与现有文档不一致之处

| 文档位置 | 文档说法 | 代码实际 |
|---|---|---|
| `DP/docs/021-统一登录与知识社区方案.md:176` | 管理员隐藏「保留原因与审计……恢复前重验引用」 | 下架没有原因字段，正文直接清空且不可恢复（`community.py:227-231`；`publication.py:343,380-383`）。`DP/docs/023-观点广场实施手册.md:72` 写的「均不能恢复」与代码一致 |
| `DP/docs/021-双端接口与联调设计.md:15` | 错误体里有 `detail.reason` | detail 是字符串；校验错误时是 `[{loc,msg,type}]` 数组（`http_errors.py:16-26,51-54`） |
| 同上 `:16` | 通过 ETag 和 `If-None-Match` 协商 | 只有 `/v1/me` 返回 ETag；网关不转发 If-None-Match（网关 L130） |
| 同上 `:17` | 列表默认 20 条、最多 100 条 | 知识服务默认 30、最多 50；中台各接口不同，见 1.7 |
| 同上 `:37` | 成员变更「需修订号和原因」 | 原因是必填字段，但不入库（`accounts.py:34-37,331`） |
| 同上 `:41` | 服务内接口 `/internal/v1/members/batch` 等 | 两个服务的 OpenAPI 中都没有 |
| 同上 `:129` | `GET /v2/contents/{id}/versions/{v}/reference-options` | 没有实现；实际用的是 `GET /v1/community/articles/{id}/permissions` |
| 同上 `:173` | `GET /v1/community/me/{collection}` 支持 comments、posts、likes、saves 四种 | 只支持 likes 和 saves；我的发布用 `posts?mine=true`，我的评论用 `GET /v1/community/comments` |
| `DP/docs/012-成员登录与企业迁移.md:60` | 「个人笔记、收藏、评论、发布、通知和 Bot 尚未开放」 | 都已实现，网关也已放行 |
| `DP/docs/021-私人知识实施手册.md:118` | 「当前没有……Bot 授权或对外检索入口」 | 已有 `bot/permissions` 和 `bot/search`；「没有后台全文索引」这一点仍然成立 |
| `KC/web/mobile/index.html:44-81` 与网关 L214 | 页面文字为「企业广场」 | 成员入口把所有「企业广场」替换成「观点广场」，新设计的命名需要统一（G21） |

## 4. 接口缺口

优先级：**高** 表示新设计的页面无法实现或无法上线；**中** 表示可以降级，但体验明显受损；**低** 表示锦上添花，或前端可以自行处理。

### 4.1 汇总

| 编号 | 初判 | 结论 | 优先级 |
|---|---|---|---|
| G01 | 观点和评论只有作者昵称，没有 author_id 和头像地址 | 确认 | 中 |
| G02 | 引用卡快照没有来源平台、来源名称和封面 | 确认 | 中 |
| G03 | 原创观点只能带 1 张图 | 确认 | 低 |
| G04 | 下架后不能恢复；举报只能驳回或下架 | 确认（有意设计）；另外直接下架没有原因字段 | 恢复：不做；下架原因：中 |
| G05 | 消息只有 comment、reply、quote、like 四种 | 确认 | 中 |
| G06 | 没有「下线其他所有设备」接口 | 部分成立 | 低 |
| G07 | 登录失败无法区分停用、未激活和密码错误 | 确认，且是有意的安全设计 | 不做 |
| G08 | 没有「保持登录」选项 | 确认；实际为空闲 12 小时、绝对 7 天 | 低 |
| G09 | `/v1/me` 没有企业显示名称 | 确认 | 中 |
| G10 | 划线、笔记、收藏没有服务端搜索和总数 | 部分成立 | 中 |
| G11 | 没有「我的转发」筛选 | 确认 | 低 |
| G12 | 评论没有回复数，群组列表没有成员数 | 确认 | 回复数：中；成员数：低 |
| G13 | 没有收听记录接口 | 确认 | 低 |
| G14 | 修改密码后其他设备是否下线 | 确认会下线，而且本机也会下线 | 前端处理 |
| G15 | 删除阅读历史是否同时清除进度 | 不成立：不会清除，两者相互独立 | 前端处理 |
| G16 | 删除收藏夹时其中的收藏怎么处理 | 不是缺口：收藏移入未分类 | 低 |
| G17 | 是否有列出来源及其引用许可的接口 | 确认没有 | 高 |
| G18 | 正文和评论的长度上限、话题规则 | 部分成立：长度都有服务端规则；话题没有服务端模型 | 低 |
| G19 至 G41 | 调研中发现的其他缺口 | 见 4.3 | 高 2 项、中 8 项、低 13 项 |

### 4.2 逐条核实（G01-G18）

#### G01 观点和评论只有作者昵称，没有 author_id 或头像地址

- **结论**：确认。
- **证据**：`discussion.py:191-197`（观点项和评论项只有 `author`（即昵称）和 `mine`）；`activity.py:10,13,22-24`（我的赞、我的收藏、通知和举报的摘要只有 `v.author`）；`engagement.py:132`（通知只有 actor_name）；`publication.py:286`（昵称是发布时的快照）。头像接口需要 user_id（`DP/app/accounts.py:135-151`）。
- **所属服务**：知识服务（社区）；头像在中台。
- **建议接口或字段**：观点项、评论项和观点引用卡增加 `author_id`；通知增加 `actor_id`；摘要增加 `author_id`。也可以直接给出 `author_avatar_url`（只在有头像时返回），省去前端用 404 探测。如果要显示当前昵称而不是快照，另加字段，待产品决定。
- **交互需求**：广场卡片、讨论区和消息中心显示头像；点头像打开资料卡（`GET /v1/members/{id}/profile` 已放行）。
- **优先级**：中。
- **补齐前的降级**：继续用昵称首字做头像（`community.mjs:125`），不提供资料卡入口。

#### G02 引用卡快照没有来源平台、来源名称和封面

- **结论**：确认。
- **证据**：`DP/app/references.py:88-94`（快照只有 content_id、version、title、author、source_url，选句另加 quoted_text 和 segments）；`discussion.py:152-167`（卡片只透出 title、author、version、can_read，可读时再加 content_id 和 source_url）。来源名称只在 `discussion.py:47-59`（permissions）里出现；平台在 `data.contents.platform`（`DP/app/knowledge_access.py:50` 已经读出，但没有输出）；封面是 `ArticleDetail.cover`（`article_detail.py:100`）。
- **所属服务**：中台（签发快照）和知识服务（输出卡片）。
- **建议接口或字段**：签发快照时写入 `platform` 和 `source_name`，发布后固定不变；卡片在 can_read 为真时，实时附上 `cover`（缩略图地址）和 `platform`。
- **交互需求**：引用卡显示平台图标、来源名称和封面缩略图。
- **优先级**：中。
- **补齐前的降级**：卡片只显示标题、作者和版本。can_read 为真时，可以按需调用 `GET /v2/contents/{content_id}` 取 platform 和 cover（每张卡一次请求，只对可视区域内的卡片做）；不可读时显示中性图标。

#### G03 原创观点只能带 1 张图片

- **结论**：确认。
- **证据**：`publication.py:55`（`image` 是单个字符串）、`:82-83`（只有 original 能带图）、`:294-298`（每条观点只插入一张）；`002_community.sql:13-16`（media 表主键为 (org_id, post_id)，单张 ≤1,500,000 字节）；`community.py:81-91`（读图接口没有序号）。
- **所属服务**：知识服务。
- **建议接口或字段**：需要多图时，media 表加序号，Draft 改为 `images[]`，观点项返回 `image_count`，读图接口加序号。数量和总大小要配合网关 1,800,000 字节的上限重新设计，或改成「先上传、后引用」两步。
- **交互需求**：多图宫格和大图浏览。
- **优先级**：低。
- **补齐前的降级**：只允许 1 张图，引用类观点不能带图；在撰写页明确提示。

#### G04 管理员下架后不能恢复；举报只能驳回或下架

- **结论**：确认，属于有意设计：移除就清空正文。另外，直接下架没有原因字段。
- **证据**：`publication.py:342-343`（"Removed text cannot be restored"）、`:380-383`（正文置空）、`:385`（删除图片）；`002_community.sql:8-9,34-35`（非 published 状态时 body 必须为 NULL，数据库层面也无法恢复）；`engagement.py:243-245`（处理动作只有 dismiss 和 hide）；`community.py:227-231`（hide 没有请求体，也没有原因）。
- **所属服务**：知识服务。
- **建议接口或字段**：不建议补恢复功能，它与「清除即不可恢复」的隐私承诺冲突；需要改的是 021 方案文档（见 3.3）。建议给 `POST …/hide` 增加 `reason`（1-500），写入事件或审计，供 `#/me/admin/audit` 查看。如果举报处理需要「警告」「转交」等动作，要扩展 Decision 模型和数据库 CHECK（`003_activity.sql:34`）。
- **交互需求**：下架确认框说明不可恢复，并要求填写原因。
- **优先级**：恢复功能不做；下架原因为中。
- **补齐前的降级**：需要留痕时，让管理员走举报流程处理（处理理由会存为 decision）；直接下架只做二次确认。

#### G05 消息只有 comment、reply、quote、like，没有系统通知和群组通知

- **结论**：确认。
- **证据**：`003_activity.sql:20`（kind 的 CHECK 只允许这四种）；`activity.py:35-57`（只在点赞、回复、评论、引用时产生消息）；`groups.py:88-99`（加入和移出群组只写 group_events）；`engagement.py:297-322`（处理举报不发消息）；`publication.py:342-391`（下架不通知作者）。
- **所属服务**：知识服务。
- **建议接口或字段**：扩展 notifications.kind（如 group_added、group_removed、report_resolved、content_hidden、system），或者新建系统通知表；消息项增加跳转需要的字段（如 group_id）。
- **交互需求**：消息中心增加「系统」分类；被加入群组、举报有结果、内容被下架时提醒。
- **优先级**：中。
- **补齐前的降级**：消息中心只展示四类互动消息；群组变化在刷新 `#/plaza/groups` 时才能发现；举报提交后只在本地提示。

#### G06 没有「下线其他所有设备」接口，只能逐个 DELETE

- **结论**：部分成立。确实没有「保留本机、下线其他设备」的接口，但有 `POST /v1/auth/logout-all`（退出全部设备，含本机），也可以用 `DELETE /v1/auth/sessions/{id}` 逐个下线。
- **证据**：`login.py:209-212,221-229`；`session_store.py:77-94`（logout-all 调用 revoke：auth_epoch+1、撤销全部会话、作废未用的码）；`login.py:228`（清除本机 Cookie）。
- **所属服务**：中台。
- **建议接口或字段**：`POST /v1/auth/sessions/revoke-others`：只撤销 current=false 的会话，返回撤销数量。是否同时作废未用的码，由安全负责人决定。
- **交互需求**：`#/me/security` 提供「下线其他设备」一键操作。
- **优先级**：低。
- **补齐前的降级**：前端先调 `GET /v1/auth/sessions`，再对 current=false 的设备逐个 DELETE；单个失败不影响其他设备，全部完成后刷新列表。「退出全部设备」直接调用 logout-all，然后跳转登录页。

#### G07 登录失败无法区分停用、未激活和密码错误

- **结论**：确认，而且是有意的安全设计，不建议补。
- **证据**：`login.py:28`（账号不存在时用假哈希计算，耗时与真实校验一致）、`:76-80`（没有密码哈希即失败，对应未激活）、`:141`（状态不是 active 即失败，对应停用）、`:150-151`（失败统一记为 denied 审计）、`:168-169`（统一返回 401 "Invalid credentials"）。`DP/docs/021-双端接口与联调设计.md:26` 也明确「不区分不存在、停用、未激活」。
- **所属服务**：中台。
- **建议接口或字段**：不改。
- **交互需求**：登录页统一提示，并给出两个入口：「首次使用请激活」和「忘记密码请联系管理员获取重置码」。
- **优先级**：不做。
- **补齐前的降级**：同上。

#### G08 没有「保持登录」选项

- **结论**：确认没有这个选项。实际数值：空闲期限 12 小时（滑动续期），绝对期限 7 天，Cookie Max-Age 7 天。
- **证据**：`login.py:35-39`（Login 模型没有 remember 字段，传了会返回 422）、`:160-165`（空闲 12 小时，绝对 7 天）；`session_store.py:44-54`（Max-Age 604800）、`:124-134`（距上次记录超过 5 分钟才续期，且 `/v1/auth/session`、`/stream`、`/processing`、`/jobs/` 不续期）。
- **所属服务**：中台。
- **建议接口或字段**：如果产品需要，在 Login 增加 `remember`，例如不勾选时改用会话 Cookie 并缩短空闲期。这需要安全评审。
- **交互需求**：登录页的「保持登录」勾选框。
- **优先级**：低。
- **补齐前的降级**：不显示这个选项；在登录页或 `#/me/security` 说明「7 天内有效，12 小时无操作需重新登录」。

#### G09 `/v1/me` 没有企业显示名称，只有 org_code

- **结论**：确认。
- **证据**：`accounts.py:93-104`（只有 org_code）；`login.py:113-119` 和 `session_store.py:110-112`（会话视图也只有 org_code）。企业名称存在 `identity.organizations.name`（`DP/database/migrations/003_sources.sql:3-6`）。
- **所属服务**：中台。
- **建议接口或字段**：`GET /v1/me` 和 `GET /v1/auth/session` 增加 `org_name`。
- **交互需求**：`#/me` 顶部和 `#/me/profile` 显示企业名称。
- **优先级**：中。
- **补齐前的降级**：显示 org_code，或沿用网关注入的「企业内部」标签（网关 L214）。

#### G10 划线、笔记、收藏没有服务端搜索，也没有总数

- **结论**：部分成立。资料库列表接口确实没有关键词和总数。唯一的服务端检索是 Bot 检索，它要求先授权，而且每次只扫描一页 30 条。
- **证据**：`reads.py:125-173`（只支持 content_id、folder_id、unfiled、color、cursor、limit）；`personal_bot.py:89-125`（须先调用 `PUT bot/permissions`，否则 403；单页过滤）；`knowledge.mjs:449-482`（前端拉取全部记录后在本地过滤和计数，计数在 L459）。
- **所属服务**：知识服务。
- **建议接口或字段**：资料库列表增加 `query`（匹配标题、作者、选文和笔记正文）；新增 `GET /v1/knowledge/summary`，返回划线、笔记、收藏的数量，以及每个收藏夹和「未分类」的篇数。
- **交互需求**：`#/me/highlights`、`#/me/notes`、`#/me/saves` 的搜索框和数量徽标；收藏夹列表显示篇数。
- **优先级**：中。
- **补齐前的降级**：沿用现有做法，逐页（limit=50）拉取全部记录，在本地过滤和计数，显示「已加载 N 条」；记录多时分批渲染。不要用 Bot 检索代替。

#### G11 没有「我的转发」单独筛选

- **结论**：确认。
- **证据**：`community.py:42-56`（只有 mine 参数）；`engagement.py:174-180`（搜索没有类型和作者参数）。观点项带 kind 字段（`discussion.py:192`）。
- **所属服务**：知识服务。
- **建议接口或字段**：`GET /v1/community/posts` 增加 `kinds` 参数（如 quote_article、quote_highlight、quote_post）。
- **交互需求**：`#/me/activity` 增加「我的转发」标签。
- **优先级**：低。
- **补齐前的降级**：调用 `posts?mine=true`，在前端按 kind 过滤。一页过滤后可能为空，要继续翻页。

#### G12 评论没有每条的回复数；群组列表没有成员数

- **结论**：确认。
- **证据**：`discussion.py:198-205`（评论项没有回复数；观点的 comment_count 是整个讨论的已发布评论数，含回复，见 `discussion.py:212-213`）；`groups.py:102-116`（列表只有 id、name、revision、archived_at、joined）；`groups.py:119-132`（只有管理员能看到的详情里有 members 数组）；`004_groups.sql:48-49`（普通成员只能读到自己的成员关系）。
- **所属服务**：知识服务。
- **建议接口或字段**：评论项增加 `reply_count`（已发布的直接回复数）；群组列表增加 `member_count`。
- **交互需求**：讨论区显示「展开 N 条回复」；群组列表显示人数。
- **优先级**：回复数为中，成员数为低。
- **补齐前的降级**：观点讨论接口本身返回平铺的全部评论（含回复），前端按 parent_id 统计已加载的部分；文章评论同理。群组人数：管理员用详情接口的 members 数组长度；普通成员不显示。

#### G13 没有收听记录接口

- **结论**：确认。
- **证据**：两个服务的 OpenAPI 里都没有收听记录接口。`GET /v1/contents` 的 `listen` 字段是朗读生成状态（`contents.py:19-94`，`data.listen_status`），不是收听历史。`me.mjs:40` 显示「收听记录 · 敬请期待」。
- **所属服务**：知识服务（建议和阅读历史放在同一个库）。
- **建议接口或字段**：`POST /v1/knowledge/articles/{id}/listens`（operation_id、version、voice、position_ms）、`GET /v1/knowledge/listening`（游标分页），以及删除和清空接口，语义参照阅读历史。
- **交互需求**：`#/me/history` 增加「收听」分栏，支持继续收听。
- **优先级**：低。
- **补齐前的降级**：保留「敬请期待」，或隐藏入口。

#### G14 修改密码后是否会让其他设备下线

- **结论**：确认会下线，而且本机也会下线。
- **证据**：`login.py:276-286`（成功后返回 204 并清除 Cookie，见 L286）、`:262-273`（_set_password 调用 revoke）；`session_store.py:77-94`（auth_epoch+1、撤销全部会话、作废未用的码）。重置密码（`login.py:325-328`）同样会撤销全部会话；管理员修改成员的角色或状态，也会撤销该成员的全部会话（`accounts.py:330`）。
- **所属服务**：中台。
- **建议接口或字段**：接口不需要改。
- **交互需求**：`#/me/password` 提交前提示「修改后，包括本机在内的所有设备都需要重新登录」；成功后直接进入登录页，提示用新密码登录。
- **优先级**：前端处理。
- **补齐前的降级**：无需降级。

#### G15 删除阅读历史是否同时清除阅读进度

- **结论**：不成立。删除阅读历史不会清除阅读进度，两者相互独立。
- **证据**：`reading.py:142-151`（_clear 只把 opened_at 置空、visits 归零，只删除没有 saved_at 的行，有进度的行会保留）；`reading.py:61-68`（之后 `GET progress` 仍然返回进度）；`reading.py:101-116`（`DELETE progress` 只清进度，保留打开记录）；`003_activity.sql:76` 的注释；`activity.mjs:134` 的现有提示「续读位置……会保留」。
- **所属服务**：知识服务。
- **建议接口或字段**：不需要新接口。如果要「删除记录并清除进度」，前端先调用 `DELETE …/progress`（用列表里的 revision），再调用 `DELETE /history/{id}?through=`。顺序不能反：清除历史会改变 revision，之后再清进度会返回 412。
- **交互需求**：`#/me/history` 的删除菜单分开「移除记录」和「重置进度」，或者提供「同时清除进度」勾选框。
- **优先级**：前端处理。
- **补齐前的降级**：无需降级。

#### G16 删除收藏夹时其中的收藏如何处理

- **结论**：不是缺口，行为已经明确：删除收藏夹时，夹内收藏全部保留，移入「未分类」，每条收藏的 revision 都会变化；划线和笔记不受影响。
- **证据**：`writes.py:250-260`。
- **所属服务**：知识服务。
- **建议接口或字段**：可选：删除接口返回移动的篇数，或者由 G10 的 summary 接口提供每个收藏夹的篇数，用在确认文案里。
- **交互需求**：删除确认框写明「其中的文章会移到未分类」。删除后要重新拉取收藏列表，因为旧的 revision 已失效，继续移动收藏会返回 412。
- **优先级**：低。
- **补齐前的降级**：确认框不显示篇数；删除后刷新收藏列表。

#### G17 是否有列出来源及其引用许可的接口（供 `#/me/admin/quotes` 使用）

- **结论**：确认没有。既没有列出来源许可的接口，也没有读取单个来源许可的 GET。
- **证据**：`references.py:24-41`（只有 PUT，响应只有 `{status:"saved"}`）；`sources.py:118-144`（`GET /v1/sources` 不含许可字段）；`discussion.py:47-59` 和 `community.py:19-25`（只能按文章读取，且只有 allow_article 和 max_excerpt；未设置与已关闭都显示为 false/0；没有 basis、changed_by、updated_at）。`GET /v1/contents` 的 can_reference 和 reference_source_id 只反映整篇转发的许可。
- **所属服务**：中台。
- **建议接口或字段**：新增 `GET /v1/sources/quote-permissions`（仅管理员，可按 scope 过滤），返回 `source_id, display_name, platform, scope, allow_article, max_excerpt, basis, changed_by, updated_at, configured`；或者在 `GET /v1/sources` 里增加这些字段。PUT 应返回保存后的许可，并返回本次被撤销的授权数；支持 If-Match，防止两位管理员互相覆盖。
- **交互需求**：`#/me/admin/quotes` 列出来源、平台、整篇转发开关、摘录上限、授权依据、最近修改人和修改时间；支持编辑；收紧许可前提示影响范围。
- **优先级**：高。只靠现有接口无法完整实现该页面。
- **补齐前的降级**：用 `GET /v1/sources?include_latest=true` 列出企业来源；对有 latest_content 的来源，调用 `GET /v1/community/articles/{latest_content.id}/permissions` 读出当前的 allow_article 和 max_excerpt（每个来源一次请求）；没有文章的来源显示「未知」。授权依据无法回显，保存时要求重新填写；保存用已放行的 PUT。

#### G18 发布观点的正文上限、评论上限和话题规则

- **结论**：部分成立。长度上限都有服务端规则（数值如下）；话题没有服务端模型，只是前端约定。
- **证据与数值**：
  - 观点、文章评论、观点评论和回复的正文：去掉首尾空白后 1-5000 字符（`publication.py:26-35`；数据库同样约束，见 `002_community.sql:8-9,34-35`）。
  - 笔记 1-10000（`writes.py:51-52`）；划线附带的笔记 ≤10000（`writes.py:40`）。
  - 举报理由和处理理由 1-500（`engagement.py:240,245`）。
  - 昵称 1-40，简介 ≤500（`accounts.py:23-25`）。
  - 收藏夹名和群组名 1-48（`writes.py:63`；`groups.py:23`）。
  - 广场搜索词 ≤120（`engagement.py:177`）。
  - 划线选区总长 ≤20000（`knowledge_access.py:134`）。
  - 话题：前端用正则 `#[\p{L}\p{N}_]{1,40}` 高亮（`community.mjs:157`）。搜索只做子串匹配，`#话题` 当作普通文本参与搜索（`engagement.py:206-208`）。没有话题表、话题列表、热门话题或话题页接口。
- **所属服务**：知识服务。
- **建议接口或字段**：如果需要话题页或热门话题：发布时解析话题并入库，新增 `GET /v1/community/topics?order=hot`，并在搜索里增加 `topic` 筛选。
- **交互需求**：`#/plaza/search` 给出话题建议；点击话题进入结果页。
- **优先级**：低。
- **补齐前的降级**：前端按正则高亮话题；点击话题时调用 `POST /v1/community/search`，参数为 `{query:"#话题"}`。注意：前端 textarea 的 maxLength 按 UTF-16 计数，一个表情算 2 个字符，会比服务端更早截断。

### 4.3 补充缺口（G19-G41）

| 编号 | 缺口与证据 | 所属 | 建议接口或字段 | 交互需求 | 优先级 | 补齐前的降级 |
|---|---|---|---|---|---|---|
| G19 | **SPA 内的登录、激活和重置路由不可达**。没有会话时，访问 `/` 会被 302 到 `/ui/account.html?reader=1`（网关 L201-204），index.html 根本不会下发；`member-session.mjs:5,8-13,43` 遇到 401 也会跳走。认证接口本身已放行（L41），也不需要 CSRF | 网关和移动端启动脚本 | 网关在没有会话时也下发 index.html（或单独的登录页）；member-session 在 401 时渲染 `#/login*`，而不是跳转 | `#/login`、`#/login/activate`、`#/login/reset` 使用新设计 | 高 | 继续用 `/ui/account.html`（account.js）完成登录、激活和重置；SPA 的 `#/login*` 跳转过去 |
| G20 | **静态资源白名单过窄**。只放行 `/`、`/mobile/[a-z-]+.(mjs/css)`（不含数字、下划线和子目录）和 `/marks/tang-sail.svg`，Content-Type 映射只有 html、mjs、css、svg（网关 L205-217）。新设计的平台图标、图片、字体和子目录模块都会返回 404 | 网关 | 扩展白名单，允许 `/mobile/assets/` 下的 svg、png、webp、woff2 等，并补齐 Content-Type | 平台图标、空状态插图、字体 | 高 | 图标以内联 SVG 写进 JS 模块；模块文件名只用小写字母和连字符；不用 Web 字体 |
| G21 | **首页改写依赖固定字符串**。网关只把精确的 `src="/mobile/app.mjs"` 替换成 member-session.mjs，并把所有「企业广场」替换成「观点广场」（网关 L213-214）。新的 index.html 一旦改了这个标签，就不会注入会话脚本，写请求会因为缺少 CSRF 返回 403；新设计里的「企业广场」也会显示成「观点广场」 | 网关 | 改用明确的占位符或独立的成员入口 HTML；统一产品命名 | — | 中 | 保留 `<script type="module" src="/mobile/app.mjs"></script>` 原样；先确定命名 |
| G22 | **登录后回不到原路由**。account.js 从阅读页登录成功后固定跳回 `/`（`account.js:93`），登录地址也不带返回参数（`member-session.mjs:5`） | 中台页面和移动端 | 支持经过校验的同源返回参数（只允许 `#/` 开头的哈希） | 从深链接被要求登录后，回到原页面 | 中 | 登录后落在 `#/` |
| G23 | **群组内容的举报，未加入该群组的管理员看不到，也处理不了**。管理员不继承群组读权限（`004_groups.sql:83-92`），reports 表还有按目标可见性限制的策略（`004_groups.sql:93-96`），所以举报队列里根本没有这些举报；按 id 处理举报或直接下架都会返回 404（`engagement.py:274-322`；`publication.py:344-346`） | 知识服务 | 为治理流程设专门的可见性（例如管理员可以看到被举报的群组内容摘要），或在提交举报时快照摘要 | `#/me/admin/reports` 完整显示所有举报 | 中 | 需要治理某个群组时，让管理员加入该群组；举报页提示「群组内的举报只有群内管理员可见」 |
| G24 | **普通成员看不到群组成员和人数；变更记录只对管理员开放，只有最近 50 条，且只有 user_id**（`groups.py:119-132`；`004_groups.sql:48-49`） | 知识服务 | 列表增加 `member_count`；新增成员可读的 `GET /v1/community/groups/{id}/members`（昵称和头像）；变更记录支持游标，并附上操作人和对象的昵称 | `#/plaza/group/:id` 显示成员；`#/plaza/group/:id/log` 支持翻页 | 中 | 成员只看到群名和群内观点；变更记录只给管理员看最近 50 条，user_id 用 `GET /v1/admin/members` 换成昵称 |
| G25 | **原因不入库**：成员变更的 `reason` 必填但从不写入（`accounts.py:34-37`，审计在 L331 只记录动作）；直接下架没有原因（`community.py:227-231`）；群组变更也没有原因 | 中台和知识服务 | 审计表增加原因或详情字段，`audit-events` 返回它；hide 增加 reason | `#/me/admin/audit` 显示原因 | 中 | 前端照常收集原因（接口要求必填），但说明暂时无法回看；下架需要留痕时走举报流程 |
| G26 | **审计信息不足**：社区和知识服务的写操作审计没有 object_id，动作名只是「方法 + 路由模板」（`session_store.py:161-163,212-231`）；`audit-events` 没有时间范围和操作人筛选，没有操作人昵称，只能 offset 分页（`accounts.py:370-388`）；只读的 POST（search、resolve-batch、publication-previews）也会产生审计 | 中台（两个服务共用中间件） | 记录路径参数作为 object_id；增加 `since/until`、`actor_id` 筛选和游标；返回操作人昵称；只读 POST 不记审计或单独分类 | `#/me/admin/audit` 支持筛选和定位对象 | 中 | 显示原始动作、结果和时间；按动作精确筛选；actor_id 用成员列表换成昵称 |
| G27 | **资料库、历史、我的赞和收藏的条目缺平台和封面**：只输出 title、author、latest（`reads.py:169`；`reading.py:131`；`activity.py:22-24`）；`knowledge_access.py:50` 已经读出 platform，但没有输出 | 知识服务 | 条目增加 `platform` 和 `cover` 缩略图地址 | 列表显示平台图标和缩略图 | 中 | 不显示平台和封面；或者只对可视区域内的条目按需调用 `GET /v2/contents/{id}` |
| G28 | **收藏分成两套**：文章收藏在 knowledge，可以分收藏夹；观点和评论的收藏在 community reactions，不能分收藏夹。文章不能走社区收藏（`engagement.py:48-49`），收藏夹也只能放文章（`writes.py:263-289`）。两边的游标类型和排序也不同 | 知识服务 | 允许社区收藏指定 folder_id，或提供统一的「我的收藏」聚合接口 | `#/me/saves` 统一列表和收藏夹 | 中 | `#/me/saves` 分成两个标签：「文章」（可以分收藏夹）和「讨论」（不能分收藏夹） |
| G29 | 普通成员没有成员目录，只能按 id 读资料（`accounts.py:86-90`；成员列表仅限管理员，L220-228） | 中台 | 只读的成员目录（昵称和头像，可搜索） | 提及成员、群组成员展示 | 低 | 不提供成员浏览 |
| G30 | 举报人看不到处理结果：队列只对管理员开放（`engagement.py:274-279`），尽管行级安全允许举报人读自己的举报（`003_activity.sql:70-71`）；提交举报只返回 `{id,status}`，处理后也不发消息 | 知识服务 | `GET /v1/community/me/reports`；处理后发系统消息（见 G05） | 「我的举报」 | 低 | 提交后提示「已提交，管理员会处理」，不做后续展示 |
| G31 | 同一目标的多条举报不会联动：处理时只更新当前这一条（`engagement.py:318-320`），其他待处理的举报会留在队列里，之后处理时变成 unavailable | 知识服务 | 按目标合并举报，或处理时一并处理同一目标的待处理举报 | 举报队列按目标分组 | 低 | 前端按目标分组显示，逐条处理 |
| G32 | 游标锚点会失效：锚点观点被撤回后，下一页返回 404（`discussion.py:239-242`）；搜索返回空页（`engagement.py:211`）；资料库的游标记录被删除后返回 404（`reads.py:153-154`） | 知识服务 | 改用不依赖记录存在的游标（例如编码后的「时间 + id」） | 无限滚动更稳定 | 低 | 带游标的请求返回 404 时，从第一页重新加载 |
| G33 | 热门和首页编排：`order=hot` 时，零分的观点也会按时间排在后面；7 天窗口只限制互动发生的时间，不限制观点发布时间；作者自己的互动不计分（`engagement.py:191-212`）。没有日期筛选或按日分组 | 知识服务 | 增加 `min_score`、发布时间范围（since）参数 | 「近 7 天热门前三」「按日最新观点」 | 低 | 热门前三请求 `limit=3` 后，只显示 `score>0` 的（现有做法见 `community.mjs:171`）；按日分组在前端按 created_at 处理 |
| G34 | 头像和图片无法缓存：网关强制 no-store（L179），中台对 `/v1` 也设了 no-store（`session_store.py:202-203`），没有 ETag | 网关和中台 | 带版本号的头像和图片地址，允许 private 缓存 | 列表滚动更流畅 | 低 | 在 SPA 内用内存缓存 blob 地址 |
| G35 | references 接口前端用不上：网关放行了（L35-36），但社区响应不返回授权 id（`discussion.py:114-169`） | 中台和知识服务 | 不需要补，这是有意设计；撤销引用用 `DELETE …/citation` | — | 低 | 不使用这两个接口 |
| G36 | 实时摘要模式跨端口跳转时，只保留 `#/a/:id`、`#/`、`#/me`、`#/flash-news`、`#/plaza`（`reader-route.mjs:12-13`），新路由会被丢弃；只影响本地演示端口 | 移动端 | 白名单加入新路由，或改成前缀校验 | 本地演示时深链接可用 | 低 | 本地演示从首页进入 |
| G37 | 资料字段少：只有昵称、简介和头像，没有部门、职位等；`PATCH /v1/me` 省略 bio 会清空简介（`accounts.py:23-25,127`） | 中台 | 按需增加资料字段；PATCH 只更新传入的字段 | `#/me/profile` | 低 | 前端每次都带上当前的 bio |
| G38 | 发图要传两次：预览和确认都要带完整的 Base64（签名绑定图片），预览只返回 has_image，不返回处理后的图片（`publication.py:104-107,239-253`） | 知识服务 | 先上传、返回媒体令牌，草稿只引用令牌；预览返回处理后的缩略图 | 弱网发图 | 低 | 本地用 object URL 预览；确认时再传一次 |
| G39 | 设置不在服务端同步：没有用户偏好接口（字号、主题、消息开关等）；只有 Bot 授权在服务端 | 中台或知识服务 | `GET/PUT /v1/me/preferences` | `#/me/settings` 跨设备一致 | 低 | 存在本地 localStorage，按设备生效 |
| G40 | 群组重名时，409 的提示文字是 "Folder name or linked resource conflict"（`store.py:44-45` 统一转换了唯一约束冲突；`004_groups.sql:11`）。409 还可能来自 "Group operation reused" 或 "Group archived" | 知识服务 | 返回明确的错误 detail，例如 "Group name exists" | — | 低 | 新建或改名时收到 409，提示「群名已被使用，或操作已变化，请刷新」（`groups.mjs:169` 现在都当作重名处理） |
| G41 | 群组名单里只要有一个成员在此期间被停用，整次保存就返回 422（`groups.py:68-77`） | 知识服务 | 返回无效的 user_id 列表 | 编辑页标出无效成员 | 低 | 收到 422 后重新拉取成员列表，自动去掉非在职成员，再让管理员确认 |

## 5. 相关文档

- [README.md](README.md)
- [03-用户权限与页面权限矩阵.md](03-用户权限与页面权限矩阵.md)
- [04-企业广场实施文档.md](04-企业广场实施文档.md)
- [05-我的与个人知识库实施文档.md](05-我的与个人知识库实施文档.md)
- [09-功能进度表.md](09-功能进度表.md)
