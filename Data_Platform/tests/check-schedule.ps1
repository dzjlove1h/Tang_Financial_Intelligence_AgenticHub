param([string]$BaseUrl = 'http://127.0.0.1:18761')
$ErrorActionPreference = 'Stop'
$org = 'acceptance-' + [guid]::NewGuid()
. (Join-Path $PSScriptRoot 'local-api.ps1')
$owner = New-Member 'Scheduler test' 'member'
$source = (Request POST sources $owner @{platform='x';display_name='Schedule author';scope='personal'}).id
function Stage($value) {
    $doc = @{platform='x';source_ref=$source;body_text=$value;retention_basis='自有测试资料'}
    $null = Request POST "sources/$source/inputs" $owner @{operation_id=[guid]::NewGuid();document=$doc}
}
$start = [datetimeoffset]::UtcNow.AddMinutes(-1)
Stage 'Before window end'
$end = [datetimeoffset]::UtcNow
Stage 'After window end'
$window = @{start=$start.ToString('o');end=$end.ToString('o')}
$audit = Request POST "sources/$source/reconciliations" $owner $window
if ($audit.checked -ne 1 -or $audit.missing.Count -ne 1) {throw 'Window mismatch'}
$repair = Request POST "sources/$source/sync" $owner @{operation_id=[guid]::NewGuid();range_start=$window.start;range_end=$window.end}
if ($repair.mode -ne 'reconcile' -or $repair.detail_count -ne 1) { throw 'Backfill exceeded its window' }
$audit = Request POST "sources/$source/reconciliations" $owner $window
if ($audit.missing.Count -ne 0) {throw 'Repair failed'}
$policy = @{enabled=$true;min_seconds=5;max_seconds=30;priority=2}
try {
    $null = Request PUT "sources/$source/local-schedule" $owner $policy
    $deadline = [datetime]::UtcNow.AddSeconds(35)
    do {
        Start-Sleep -Milliseconds 350
        $state = @(Request GET sources $owner)[0]
    } until ($state.content_count -eq 2 -or [datetime]::UtcNow -gt $deadline)
    if ($state.content_count -ne 2) {throw 'Scheduler failed to ingest remaining content'}
} finally {
    $policy.enabled=$false
    $null = Request PUT "sources/$source/local-schedule" $owner $policy
}
Write-Output "PASS bounded reconciliation, repair and scheduled local incremental discovery"
