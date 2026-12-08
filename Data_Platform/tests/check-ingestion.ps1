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
