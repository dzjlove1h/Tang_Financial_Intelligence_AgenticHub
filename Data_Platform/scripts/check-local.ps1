#requires -Version 7.4
param([switch]$WithModels, [switch]$Browser)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$project = 'tang-acceptance-'+[guid]::NewGuid().ToString('N')
$names = 'COMPOSE_PROJECT_NAME','DP_PORT','TEST_BASE_URL'
$old = @{}
foreach ($name in $names) { $old[$name] = [Environment]::GetEnvironmentVariable($name) }
Push-Location $root
try {
    $socket = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,0)
    $socket.Start()
    try { $env:DP_PORT = [string]$socket.LocalEndpoint.Port } finally { $socket.Stop() }
    $env:COMPOSE_PROJECT_NAME = $project
    $env:TEST_BASE_URL = "http://127.0.0.1:$env:DP_PORT"
    $baseUrl = $env:TEST_BASE_URL
    docker compose up -d --wait
    if ($LASTEXITCODE) { throw 'Isolated stack failed to start' }
    & ./scripts/check-foundation.ps1 -Port ([int]$env:DP_PORT)
    & ./scripts/export-schema.ps1 -Check
    foreach ($name in 'sources','ingestion','schedule','storage','anchors','speech','references','tools','export') {
        if ($name -eq 'speech') {
            & ./tests/check-speech.ps1 -BaseUrl $baseUrl -Browser:$Browser
        } else {
            & "./tests/check-$name.ps1" -BaseUrl $baseUrl
        }
    }
    Get-Content -Raw -Encoding utf8 tests/check_providers.py | docker compose exec -T api python -
    if ($LASTEXITCODE) { throw 'Provider budget regression failed' }
    Get-Content -Raw -Encoding utf8 tests/check_recovery.py | docker compose run --rm --no-deps -T migrate python -
    if ($LASTEXITCODE) { throw 'Run recovery regression failed' }
    if ($WithModels) {
        docker compose --profile ai --profile media up -d --wait model media
        if ($LASTEXITCODE) { throw 'Local model services unavailable' }
        Get-Content -Raw -Encoding utf8 tests/check_enrichment.py | docker compose run --rm --no-deps -T migrate python -
        if ($LASTEXITCODE) { throw 'Model retry regression failed' }
        & ./tests/check-media.ps1 -BaseUrl $baseUrl
    }
    if ($Browser) {
        node tests/check-management.cjs
        if ($LASTEXITCODE) { throw 'Browser regression failed' }
    }
    Write-Output "PASS isolated local acceptance (models=$WithModels, browser=$Browser)"
} finally {
    docker compose -p $project --profile ai --profile media down -v
    foreach ($name in $names) { [Environment]::SetEnvironmentVariable($name, $old[$name]) }
    Pop-Location
}
