# Run from Data_Platform using PowerShell 7 and Docker Compose v2.
param(
    [string]$ApiImage = 'tang-data-platform-api:dev',
    [string]$Python = '.venv/Scripts/python.exe',
    [string]$DependencyDir,
    [switch]$Proxies
)
$ErrorActionPreference = 'Stop'
Push-Location (Split-Path -Parent $PSScriptRoot)
$original = @{}
function Set-FlashTestVariable([string]$Key, [string]$Value) {
    if (!$original.ContainsKey($Key)) { $original[$Key] = [Environment]::GetEnvironmentVariable($Key) }
    [Environment]::SetEnvironmentVariable($Key, $Value)
}
function Get-FlashTestPort {
    $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,0)
    try {
        $listener.Start()
        return $listener.LocalEndpoint.Port
    } finally { $listener.Stop() }
}
function Wait-FlashList {
    for ($try=0; $try -lt 60; $try++) {
        try {
            return Invoke-RestMethod "$env:TEST_BASE_URL/v1/flash-news" -Headers $headers -TimeoutSec 3 -NoProxy
        } catch { Start-Sleep -Seconds 1 }
    }
    throw 'Fixture API not ready'
}
$started = $false
try {
    $dbPort = Get-FlashTestPort
    do { $apiPort = Get-FlashTestPort } until ($apiPort -ne $dbPort)
    $path = (Get-Location).Path
    if ($DependencyDir) { $path += [IO.Path]::PathSeparator + (Resolve-Path $DependencyDir).Path }
    $vars = @{
        COMPOSE_PROJECT_NAME="tang-acceptance-flash015-fixture-$([guid]::NewGuid().ToString('N').Substring(0,10))"
        COMPOSE_FILE=(Resolve-Path 'compose.flash-test.yaml').Path
        FLASH_TEST_IMAGE=$ApiImage
        FLASH_API_PORT=$apiPort
        TEST_BASE_URL="http://127.0.0.1:$apiPort"
        DP_FLASH_ORG_ID=[guid]::NewGuid()
        DP_ENV='local'
        NO_PROXY='127.0.0.1,localhost'
        PYTHONPATH=$path
        PGHOST='127.0.0.1'
        PGPORT=$dbPort
        PGDATABASE='platform'
        PGUSER='dp_app'
    }
    foreach ($key in 'APP_DB_PASSWORD','IDENTITY_DB_PASSWORD','DB_ADMIN_PASSWORD','OBJECT_SECRET') {
        $vars[$key]=[guid]::NewGuid().ToString('N')
    }
    $vars.PGPASSWORD=$vars.APP_DB_PASSWORD
    foreach ($key in $vars.Keys) { Set-FlashTestVariable $key $vars[$key] }
    & $Python -B -c "import playwright,psycopg2,pydantic"
    if ($LASTEXITCODE) { throw 'Host Python dependencies missing' }
    $started = $true
    docker compose up -d --wait db
    if ($LASTEXITCODE) { throw 'Fixture DB failed' }
    docker compose run --rm --no-deps -T migrate
    if ($LASTEXITCODE) { throw 'Migration failed' }
    $seed = @'
import json, os
from app.identity import provision
from app.db import database
name = "Flash015Fixture"
with database() as db:
    db.execute("INSERT INTO identity.organizations(id,name) VALUES (%s,%s)", (os.environ["DP_FLASH_ORG_ID"],name))
print(json.dumps(dict(FLASH_TEST_TOKEN=provision(name,"Admin","admin"),
                      FLASH_MEMBER=provision(name,"Member","member"),
                      FLASH_OTHER=provision("Other015","Other","admin"))))
'@
    $tokens = $seed | docker compose run --rm --no-deps -T migrate python -
    if ($LASTEXITCODE) { throw 'Fixture credentials failed' }
    $tokens = $tokens | ConvertFrom-Json -AsHashtable
    foreach ($key in 'FLASH_TEST_TOKEN','FLASH_MEMBER','FLASH_OTHER') { Set-FlashTestVariable $key $tokens[$key] }
    docker compose up -d api
    if ($LASTEXITCODE) { throw 'Fixture API failed' }
    $headers=@{Authorization="Bearer $env:FLASH_TEST_TOKEN"}
    $null = Wait-FlashList
    & $Python -B -m unittest -v tests.check_flash_reading tests.check_flash
    if ($LASTEXITCODE) { throw 'Worker or API failure' }
    $list = Wait-FlashList
    docker compose restart api
    if ($LASTEXITCODE) { throw 'API restart failed' }
    $after = Wait-FlashList
    $last = $list.event_cursor
    $replay = Invoke-RestMethod "$env:TEST_BASE_URL/v1/flash-news/changes?after=$($last-1)" -Headers $headers -NoProxy
    if (!$last -or $last -ne $after.event_cursor -or $last -ne $replay.items[0].event_id) { throw 'Replay lost during restart' }
    Write-Output "PASS API restart and event replay"
    if ($Proxies) {
        & $Python -B -m tests.check_flash_proxies
        if ($LASTEXITCODE) { throw 'Same-origin proxy failure' }
    }
} finally {
    if ($started) { docker compose down }
    foreach ($key in $original.Keys) { [Environment]::SetEnvironmentVariable($key, $original[$key]) }
    Pop-Location
}
