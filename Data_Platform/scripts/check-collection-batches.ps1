#requires -Version 7.4
# Run from Data_Platform with Windows Python via uv and an existing current worker image.
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$root = Split-Path -Parent $PSScriptRoot
$project = 'dp-collector-api-check-' + [guid]::NewGuid().ToString('N')
$override = Join-Path $root ".local/$project.yaml"
$names = @('COMPOSE_PROJECT_NAME','COMPOSE_FILE','DP_ENV','PYTHONUTF8','PGHOST','PGPORT','PGUSER',
    'PGPASSWORD','PGDATABASE','PGOPTIONS','BATCH_TEST_DATABASE','DP_LOCAL_DEV_ENABLED','DP_LOCAL_DEV_MEMBER',
    'DB_ADMIN_PASSWORD','APP_DB_PASSWORD','IDENTITY_DB_PASSWORD','OBJECT_SECRET','DP_WECHAT_LINK_ONLY')
$original = @{}
foreach ($name in $names) { $original[$name] = [Environment]::GetEnvironmentVariable($name) }
Push-Location $root
try {
    $env:COMPOSE_PROJECT_NAME = $project
    $env:COMPOSE_FILE = "compose.yaml;.local/$project.yaml"
    $env:DP_ENV = 'local'
    $env:DP_LOCAL_DEV_ENABLED = $null
    $env:DP_LOCAL_DEV_MEMBER = $null
    $env:DP_WECHAT_LINK_ONLY = '0'
    $env:PYTHONUTF8 = '1'
    $env:PGOPTIONS = $null
    foreach ($name in 'DB_ADMIN_PASSWORD','APP_DB_PASSWORD','IDENTITY_DB_PASSWORD','OBJECT_SECRET') {
        [Environment]::SetEnvironmentVariable($name,[Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)))
    }
    $null = New-Item -ItemType Directory -Force -Path .local
    Set-Content -LiteralPath $override -Encoding utf8 -Value @'
services:
  db:
    ports:
      - "127.0.0.1::5432"
'@
    docker compose --project-name $project up -d --wait db objects
    docker compose --project-name $project run --rm --no-deps -T -v "$($root):/workspace:ro" -w /workspace migrate python -m app.migrate
    $env:PGHOST = '127.0.0.1'
    $listener = docker compose --project-name $project port db 5432
    if ($listener -notmatch '^127\.0\.0\.1:(\d+)$') { throw 'Missing isolated loopback database' }
    $env:PGPORT = $Matches[1]
    $env:PGUSER = 'postgres'
    $env:PGPASSWORD = $env:DB_ADMIN_PASSWORD
    $env:PGDATABASE = 'platform'
    $env:BATCH_TEST_DATABASE = '1'
    uv run --python 3.12 --no-project --with-requirements requirements.txt --with tzdata python -m unittest -v tests.check_collection_batches
} finally {
    try {
        if (Test-Path -LiteralPath $override) {
            docker compose --project-name $project down --volumes
            Remove-Item -LiteralPath $override
        }
    } finally {
        foreach ($name in $names) { [Environment]::SetEnvironmentVariable($name,$original[$name]) }
        Pop-Location
    }
}
