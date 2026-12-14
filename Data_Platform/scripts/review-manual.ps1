#requires -Version 7.4
# 026 G8. One previously approved version on the local machine, read-only. No model option.
[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateSet('faf33966','981a3072','faf45c42','d5d61ab4','7b8a193b','3ac75d9a','ba0699a5','d844a85f')]
    [string]$Sample,
    [ValidateSet("tang-020-manual-api-1","tang-data-platform-api-1")]
    [string]$Container="tang-020-manual-api-1"
)
$ErrorActionPreference='Stop'
$OutputEncoding=[Text.UTF8Encoding]::new($false)
$source=Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $PSScriptRoot '../tests/review_g8.py')
$oldOperator=$env:DP_G8_OPERATOR
try {
    $cfg=(docker inspect tang-data-platform-api-1 | ConvertFrom-Json)[0]
    $env:DP_G8_OPERATOR=(($cfg.Config.Env | Where-Object { $_ -like "DP_LOCAL_DEV_MEMBER=*" }) -split '=',2)[1]
    if ($env:DP_G8_OPERATOR -notmatch '^([a-f0-9-]{36}/)[a-f0-9-]{36}$') {throw 'Missing review operator'}
    $source | docker exec -i -e DP_G8_OPERATOR -e 'PGOPTIONS=-c default_transaction_read_only=on -c statement_timeout=8000' `
        -e DP_G8_REVIEW=read-only -e DP_MM_ALLOW_PAID=false -e DP_MM_AUTO_UPGRADE=false `
        -e DP_MM_NATIVE_VIDEO=false -e DP_MM_MEDIA_API=false $Container python - $Sample
    if ($LASTEXITCODE) {throw 'Review stopped. Check the selected scope, installed API and data rights.'}
} finally { $env:DP_G8_OPERATOR=$oldOperator }
