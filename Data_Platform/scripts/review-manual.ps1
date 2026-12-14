#requires -Version 7.4
# 026 G8. One previously approved version on the local machine, read-only. No model option.
[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateSet('faf33966','981a3072','7b8a193b','3ac75d9a','ba0699a5','d844a85f')]
    [string]$Sample
)
$ErrorActionPreference='Stop'
$OutputEncoding=[Text.UTF8Encoding]::new($false)
$source=Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $PSScriptRoot '../tests/review_g8.py')
$source | docker exec -i -e 'PGOPTIONS=-c default_transaction_read_only=on -c statement_timeout=8000' `
    -e DP_G8_REVIEW=read-only -e DP_MM_ALLOW_PAID=false -e DP_MM_AUTO_UPGRADE=false `
    -e DP_MM_NATIVE_VIDEO=false -e DP_MM_MEDIA_API=false tang-data-platform-api-1 python - $Sample
if ($LASTEXITCODE) {throw 'Review stopped. Check the selected scope, installed API and data rights.'}
