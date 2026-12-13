param([string]$BaseUrl='http://127.0.0.1:18761')
$ErrorActionPreference='Stop'
$org='acceptance-'+[guid]::NewGuid()
. (Join-Path $PSScriptRoot 'local-api.ps1')
$owner=New-Member 'Billing owner' 'member'
$other=New-Member 'Other member' 'member'
$source=(Request POST sources $owner @{platform='x';scope='personal';display_name='本地费用样例'}).id
$attempt=[guid]::NewGuid()
$sql="INSERT INTO data.provider_usage_records(attempt_id,provider_id,endpoint,source_ref,response_status,unit_cost,total_cost,currency,request_id) VALUES ('$attempt','manual-x','manual_import','$source','timeout',2,2,'CNY','synthetic-timeout')"
docker compose exec -T db psql -v ON_ERROR_STOP=1 -U postgres -d platform -c $sql
if ($LASTEXITCODE) {throw 'Could not seed isolated statement fixture'}
function Read-Cost { (Request GET monitoring $owner).costs[0] }
function Reconcile($amount,$currency,$ref,[switch]$Reject) {
    $output=docker compose exec -T api python -m app.operator reconcile-charge --attempt-id $attempt --amount $amount --currency $currency --reference $ref 2>&1
    if ($Reject) {if (!$LASTEXITCODE) {throw 'Conflicting statement accepted'}; return}
    if ($LASTEXITCODE) {throw 'Statement confirmation failed'}
    return ($output|ConvertFrom-Json)
}
try {
    $before=Read-Cost
    if ([decimal]$before.reserved_cost -ne 2 -or [decimal]$before.confirmed_cost -ne 0 -or $before.awaiting_settlement -ne 1) {throw 'Pending charge reported as confirmed'}
    Reconcile 0.75 USD fixture -Reject
    $first=Reconcile 0.75 CNY fixture
    $second=Reconcile 0.75 CNY fixture
    if ($first.replayed -or !$second.replayed) {throw 'Confirmation replay mismatch'}
    Reconcile 1 CNY fixture -Reject
    Reconcile 0.75 CNY other -Reject
    $after=Read-Cost
    if ($after.calls -ne 1 -or [decimal]$after.cost -ne 0.75 -or [decimal]$after.reserved_cost -ne 0 -or [decimal]$after.confirmed_cost -ne 0.75 -or $after.awaiting_settlement -ne 0) {throw 'Final charge mismatch'}
    if ((Request GET monitoring $other).costs.Count -ne 0) {throw 'Charges leaked across private sources'}
    $usage=docker compose exec -T api python -m app.operator usage
    if ($LASTEXITCODE) {throw 'Usage report failed'}
    $row=($usage|ConvertFrom-Json)|Where-Object id -eq 'manual-x'
    if ([decimal]$row.spent -ne 0.75 -or [decimal]$row.reserved_cost -ne 0 -or [decimal]$row.confirmed_cost -ne 0.75) {throw 'CLI and monitoring disagree'}
} finally {
    docker compose exec -T db psql -v ON_ERROR_STOP=1 -U postgres -d platform -c "DELETE FROM data.provider_usage_records WHERE attempt_id='$attempt' AND source_ref='$source'" | Out-Null
    if ($LASTEXITCODE) {throw 'Could not remove synthetic statement fixture'}
}
Write-Output 'PASS outstanding reservations, statement confirmation and replay, currency conflicts and scoped cost reporting'
