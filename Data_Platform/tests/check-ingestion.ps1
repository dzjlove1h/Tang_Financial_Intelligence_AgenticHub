param([string]$BaseUrl = 'http://127.0.0.1:18761')
$ErrorActionPreference = 'Stop'
$org = 'acceptance-' + [guid]::NewGuid()
. (Join-Path $PSScriptRoot 'local-api.ps1')
$owner = New-Member 'Writer' 'member'
$other = New-Member 'Reader' 'member'
$source = (Request POST sources $owner @{platform='x';display_name='Test author';scope='personal'}).id
function Stage($native,$body) {
    $doc = @{platform='x';source_ref=$source;title='验收';external_content_id=$native;body_text=$body;retention_basis='自有测试文本'}
    $null = Request POST "sources/$source/inputs" $owner @{operation_id=[guid]::NewGuid();document=$doc}
}
Stage 'A' '版本一'
Stage 'B' '另一篇'
Stage 'A' '版本二'
$op = @{operation_id=[guid]::NewGuid();page_size=1}
$initial = Request POST "sources/$source/sync" $owner $op
if ($initial.mode -ne 'initial' -or $initial.detail_count -ne 3 -or -not $initial.cursor_id) { throw 'Discovery or details failed' }
$replay = Request POST "sources/$source/sync" $owner $op
if ($replay.id -ne $initial.id) { throw 'Replay produced a new run' }
$empty = Request POST "sources/$source/sync" $owner @{operation_id=[guid]::NewGuid()}
if ($empty.mode -ne 'incremental' -or $empty.detail_count -ne 0) { throw 'Repeated detail fetch' }
$articles = Request GET contents $owner
if ($articles.items.Count -ne 2) { throw 'Incorrect deduplication' }
$changed = $articles.items | Where-Object version -eq 2
$unchanged = $articles.items | Where-Object version -eq 1
if ($changed.body_preview -ne '版本二' -or $changed.summary_status -ne 'unprocessed' -or
    $changed.summary_preview -or $changed.reference_source_id -or $changed.can_reference -or
    -not $changed.display_time -or $changed.display_time -ne $changed.collected_at) {
    throw 'Feed fields do not match current content or authorization'
}
$sql = "UPDATE data.contents SET published_at='2020-01-02T03:04:05Z' WHERE id='$($unchanged.id)'"
$sql | docker compose exec -T db psql -Xq -v ON_ERROR_STOP=1 -U postgres -d platform
if ($LASTEXITCODE) { throw 'Could not set isolated publication time fixture' }
$dated = (Request GET contents $owner).items | Where-Object id -eq $unchanged.id
if ($dated.display_time -ne $dated.published_at -or -not $dated.collected_at) { throw 'Feed publication time mismatch' }
$null = Request PUT "sources/$source/retention/body" $owner @{storage_allowed=$true;basis='自有测试文章'}
$null = Request PUT "sources/$source/retention/summary" $owner @{storage_allowed=$true;deepseek_summary_allowed=$true;basis='自有测试文章'}
$runId = [guid]::NewGuid()
$sql = "INSERT INTO data.content_processing_runs(id,content_id,input_content_version,model_name,prompt_version,processing_status) VALUES('$runId','$($changed.id)',2,'deepseek-flash','v1','succeeded'); INSERT INTO data.content_summaries(run_id,summary,keywords,category,tags,entities,viewpoints,input_fingerprints) SELECT '$runId','摘要验收','{}','其他','{}','{}','{}',fingerprints FROM data.summary_material('$($changed.id)',2,true) WHERE cardinality(fingerprints)>0;"
$sql | docker compose exec -T db psql -Xq -v ON_ERROR_STOP=1 -U postgres -d platform
if ($LASTEXITCODE) { throw 'Could not create isolated summary fixture' }
$summarized = (Request GET contents $owner).items | Where-Object id -eq $changed.id
if ($summarized.summary_status -ne 'succeeded' -or $summarized.summary_preview -ne '摘要验收') { throw 'Feed summary missing' }
$null = Request PUT "sources/$source/retention/summary" $owner @{storage_allowed=$false;basis='撤销摘要'}
$hidden = (Request GET contents $owner).items | Where-Object id -eq $changed.id
if ($hidden.summary_preview -or $hidden.summary_status -ne 'unprocessed') { throw 'Revoked summary leaked' }
$first = Request GET 'contents?limit=1' $owner
$next = Request GET "contents?limit=1&cursor=$($first.next_cursor)" $owner
if ($first.items.Count -ne 1 -or $next.items.Count -ne 1 -or $first.items[0].id -eq $next.items[0].id -or $next.next_cursor) { throw 'Feed pagination changed' }
$v1 = Request GET "contents/$($changed.id)/versions/1" $owner
$v2 = Request GET "contents/$($changed.id)" $owner
if ($v1.body_text -ne '版本一' -or $v2.body_text -ne '版本二') { throw 'Revision mismatch' }
$null = Request GET "contents/$($changed.id)" $other $null 404
$manager = @(Request GET sources $owner)[0]
if ($manager.content_count -ne 2 -or $manager.last_run_status -ne 'succeeded' -or -not $manager.last_success_at) { throw 'Source statistics incorrect' }
$monitor = Request GET monitoring $owner
if ($monitor.quality.content_count -ne 2 -or [decimal]$monitor.quality.detail_success_ratio -ne 1 -or $monitor.costs[0].calls -ne 3) { throw "Owner monitoring mismatch" }
$isolated = Request GET monitoring $other
if ($isolated.quality.content_count -ne 0 -or $isolated.costs.Count -ne 0) { throw "Private metrics leaked" }
Write-Output "PASS local paging, replay, empty incremental, versions, ACL and source stats; run=$($initial.id)"
