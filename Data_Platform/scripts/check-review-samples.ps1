#requires -Version 7.4
# Explicit local acceptance only. Never capture, log, tee or redirect the intermediate stream.
[CmdletBinding()]
param([Parameter(Mandatory)][ValidateSet('026-local-only')][string]$Scope)
$ErrorActionPreference='Stop'
$OutputEncoding=[Text.UTF8Encoding]::new($false)
$group='dp-accept-026-'+[guid]::NewGuid().ToString('N')
Push-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
try {
    $stack=@('compose','-p',$group,'-f','tests/compose.acceptance.yaml')
    docker @stack up -d --pull never --wait db
    if ($LASTEXITCODE) {throw 'Temporary network unavailable'}
    if ((docker network inspect "${group}_default" --format '{{.Internal}}') -ne 'true') {throw 'Network isolation failed'}
    Get-Content -Raw -Encoding utf8 -LiteralPath 'tests/acceptance_source.py' |
        docker compose exec -T -e "DP_REVIEW_PIPE=$Scope" -e PGOPTIONS="-c default_transaction_read_only=on" api python - |
        docker @stack run --rm --no-deps -T --pull never -e "DP_REVIEW_PIPE=$Scope" media python -m tests.acceptance_samples
    if ($LASTEXITCODE) {throw 'Sample check failed'}
} finally {
    docker @stack down --timeout 10
    Pop-Location
    if ($LASTEXITCODE) {throw "Check temporary project $group"}
}
