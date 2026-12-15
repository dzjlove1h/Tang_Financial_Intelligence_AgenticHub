#requires -Version 7.4
param([ValidateRange(1, 65535)][int]$Port = 4186,
      [ValidateSet('Detect','Live','Published')][string]$SummaryMode = 'Detect')

$ErrorActionPreference = 'Stop'
$community = Split-Path -Parent $PSScriptRoot
$platform = Join-Path (Split-Path -Parent $community) 'Data_Platform'
$previous = @{}
foreach ($name in 'DP_MOBILE_FEED_KEY', 'DP_MOBILE_PREVIEW_IMAGE', 'MOBILE_HOST', 'MOBILE_PORT',
                  'MOBILE_LOCAL_FEED_URL', 'MOBILE_LOCAL_LISTEN_URL') {
    $previous[$name] = [Environment]::GetEnvironmentVariable($name)
}
Push-Location $platform
try {
    $keyFile = '.local/mobile-feed-dev.key'
    if (!(Test-Path -LiteralPath $keyFile)) {
        New-Item -ItemType Directory -Path '.local' -Force | Out-Null
        [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)) |
            Set-Content -LiteralPath $keyFile -Encoding ascii -NoNewline
    }
    $env:DP_MOBILE_FEED_KEY = (Get-Content -LiteralPath $keyFile -Raw).Trim()
    $api = docker compose ps -q api
    if ($api) {
        $imageId = docker inspect --format '{{.Image}}' $api
        if ($LASTEXITCODE) { throw 'Unable to identify the running Data Platform image' }
        $env:DP_MOBILE_PREVIEW_IMAGE = 'tang-data-platform-mobile-preview:dev'
        docker image tag $imageId $env:DP_MOBILE_PREVIEW_IMAGE
        if ($LASTEXITCODE) { throw 'Unable to reuse the running Data Platform image' }
    }
    docker compose -f compose.yaml -f compose.mobile-dev.yaml up -d --no-deps mobile-feed mobile-listen
    if ($LASTEXITCODE) { throw 'Unable to start the local mobile services' }
    $env:MOBILE_HOST = '127.0.0.1'
    $env:MOBILE_PORT = [string]$Port
    $env:MOBILE_LOCAL_FEED_URL = 'http://127.0.0.1:18762'
    $env:MOBILE_LOCAL_LISTEN_URL = 'http://127.0.0.1:18763'
    Set-Location -LiteralPath $community
    & ./scripts/run-reader-server.ps1 -Mode $SummaryMode
    exit $LASTEXITCODE
} finally {
    Pop-Location
    foreach ($name in $previous.Keys) { [Environment]::SetEnvironmentVariable($name, $previous[$name]) }
}
