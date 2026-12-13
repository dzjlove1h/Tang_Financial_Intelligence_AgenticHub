# 011 本地 Provider 与预算

从项目目录用操作者 CLI 暂存一条有权保存的文本、来源 URL 或包含同样字段的 UTF-8 JSON 文件。链接按引用保存，文本和文件均需要 retention_basis。命令行与 docker exec 属于本机运维入口。

```powershell
$body = '{"platform":"x","source_ref":"local-example","body_text":"自有示例","retention_basis":"本人创作"}'
$id = [guid]::NewGuid()
$body | docker compose exec -T api python -m app.operator import --id $id
docker compose exec -T api python -m app.operator usage
Get-Content -Raw -Encoding utf8 tests/check_providers.py | docker compose exec -T api python -
```

同一输入重试请复用原 id。同 id 且内容相同返回 replayed，冲突负载被拒绝。平台和 Provider 的配额均按 UTC 自然日及自然月计算。先锁预算行再计算本次预留，未知计费状态保留预留；单次尝试单独记录源标识、请求 ID、单位成本和实际计费。达到 80% 显示 warning。本地四个 manual Provider 价格为零，每个平台默认 1000 次/日。外部 Provider 尚未准入。

2026-12-08，本地数据库回滚测试通过人工输入、重放、冲突、无可用端点、双层预算、日配额、失败收费和预警。实际供应商接口切换及账单核对待获得凭据后验证。

### 导入已获准保存的 X 时间线文件

从本机 /docs 打开 POST /v1/sources/{source_id}/imports/x-timeline。提交 operation_id、retention_basis 和 page。page 包含 data 数组及 includes.users；数据中台用 author_id 找到用户名，再与已配置来源的 handle 比对。每页最多 100 条，同一次导入重试复用 operation_id。成功后调用来源的 sync，即可查询正文和版本。实际费用归入本地人工导入。[X 时间线响应格式](https://docs.x.com/x-api/users/get-posts)

2026-12-08，tests/check-export.ps1 使用两条自有样例，验证整页作者不匹配时回滚、重放、分页同步及私有来源隔离。外部调用、远端游标和供应商切换仍待准入后验证。

### 设置调用配额

本机运维入口可对已登记的平台和 Provider 调整每日调用数和每月金额。金额单位见 usage 的 currency。下面将人工 X 来源的日配额设置为 1000、月预算为零，并启用本地入口。

```powershell
docker compose exec -T api python -m app.operator limits provider manual-x --daily-calls 1000 --monthly-budget 0 --enabled
docker compose exec -T api python -m app.operator limits platform x --daily-calls 1000 --monthly-budget 0
```

使用 --no-enabled 暂停该 Provider；省略启停参数时只改配额。2026-12-08 在回滚事务内验证暂停后拒绝新调用、恢复后正常导入和双层预算；现有配置与账单保留。

### 查看来源能力并切换文件格式

GET /v1/sources/{source_id}/import-capabilities 返回当前成员可见来源的本地 Provider、运维启停状态和支持的文件格式。四个平台均支持 normalized；X 另支持 x-timeline。每次写入仍检查平台及 Provider 配额。

POST /v1/sources/{source_id}/imports/normalized 可接收最多 100 条已获准保存的内容。请求包含 operation_id 和 documents 数组。每条沿用 011 单条人工输入字段，额外要求 external_content_id；source_ref 填所选来源的中台 UUID，platform 填其平台。每条分别记录 retention_basis。来源标识不匹配时整页回滚。

两个适配器均先核对账号，再列出页内内容 ID 并按 ID 取详情。相同来源、operation_id 和内容 ID 在两种格式间共用幂等键。等价内容返回 replayed，冲突内容返回 409。合法修订使用新的 operation_id，经 sync 生成同一文章的新版本。两种格式均处理本地文件；远端权限、游标和供应商收费另需验证。

2026-12-08，增量用例 011/export 实测 X 时间线换为 normalized 后原两条均重放，更正一条生成版本 2，文章总数仍为 2；另验证微信来源导入、错源整页拒绝，以及其他成员访问私有来源返回 404。

### 确认调用费用

本机运维命令可按 attempt_id 录入供应商账单上的实际金额、原币种与账单行号。例如，在 PowerShell 设置实际的 $attempt 和 $reference 后执行：

```powershell
docker compose exec -T api python -m app.operator reconcile-charge --attempt-id $attempt --amount 0.75 --currency CNY --reference $reference
```

账单确认保留原单位价格、请求状态和耗时，金额为零会释放预留。相同依据及金额可安全重放；不同金额、不同依据或币种不匹配时返回错误。若供应商收费高于预留，按实录入，后续请求按剩余预算判断。usage 中 spent 表示总占用，confirmed_cost 与 reserved_cost 分别列出已知费用及待确认金额。

2026-12-08，仅执行 011 的 budget、billing 增量用例。使用本地样例验证超时保留额度、免收释放、预留 2 元确认 0.75 元、重复确认、拒绝冲突、迟到的响应保留已对账金额，以及私有来源费用隔离。真实供应商账单待验。

### 每日金额预算

limits 的 --daily-calls 控制每日调用次数，--daily-budget 控制 UTC 自然日的费用，--monthly-budget 控制月费用。平台和 Provider 两层都能设置。已有配置的 daily_budget 为空，继续沿用原月预算及调用次数。省略 --daily-budget 会保留已设日金额；--clear-daily-budget 移除单独的日金额限制。

```powershell
docker compose exec -T api python -m app.operator limits provider manual-x --daily-calls 1000 --daily-budget 0 --monthly-budget 0
docker compose exec -T api python -m app.operator usage
```

usage 的 daily_spent 和 platform_daily_spent 分别显示今日 Provider 与平台的总占用，包含待确认预留。按原请求时间归入相应 UTC 自然日。上例为零费用配置。
