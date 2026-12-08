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
