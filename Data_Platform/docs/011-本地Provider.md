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
