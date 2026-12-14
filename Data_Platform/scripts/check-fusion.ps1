# PowerShell 7, Docker. Fixtures only. Never load the live Compose stack.
param(
    [Parameter(Mandatory)][ValidateSet('D1','D2','D3','D4')][string]$Stage,
    [string]$Image='tang-data-platform-media:020c-test',
    [switch]$ExportSchema
)
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
$test='tests.check_fusion_'+$Stage.ToLowerInvariant()
$flags=@('run','--rm','--pull','never','--entrypoint','python','-w','/srv',
    '-e','PYTHONDONTWRITEBYTECODE=1','-e','DP_ENV=local','-e','DP_MM_FUSION=simulation',
    '-v',"$root/app:/srv/app:ro",'-v',"$root/tests:/srv/tests:ro")
if ($Stage -in 'D3','D4') {
    $oldFile=$env:COMPOSE_FILE
    $oldProject=$env:COMPOSE_PROJECT_NAME
    $group='dp-fusion-test-'+[guid]::NewGuid().ToString('N')
    $env:COMPOSE_FILE=(Resolve-Path -LiteralPath "$root/tests/compose.fusion.yaml").Path
    $env:COMPOSE_PROJECT_NAME=$group
    $compose=@('compose','-p',$group,'-f',$env:COMPOSE_FILE)
    try {
        docker @compose up -d --pull never --wait db
        if ($LASTEXITCODE) {throw 'temporary database'}
        if ((docker network inspect "${group}_default" --format '{{.Internal}}') -ne 'true') {throw 'network isolation'}
        $flags+=@('--network',"${group}_default",'-v',"$root/database/migrations:/srv/database/migrations:ro",
            '-e','PGHOST=db','-e','PGDATABASE=platform','-e','PGUSER=postgres','-e','DP_FUSION_TEST_ISOLATED=1',
            '-e','APP_DB_PASSWORD=fixture','-e','IDENTITY_DB_PASSWORD=fixture')
        docker @flags $Image -m app.migrate
        if ($LASTEXITCODE) {throw 'migration failed'}
        if ($ExportSchema) {
            if ((docker compose ps -q db) -ne (docker @compose ps -q db)) {throw 'unexpected export target'}
            & "$root/scripts/export-schema.ps1"
            & "$root/scripts/export-schema.ps1" -Check
        }
        docker @flags $Image -m unittest -v $test
        if ($LASTEXITCODE) {throw "020 $Stage verification failed"}
    } finally {
        docker @compose down --timeout 10
        $env:COMPOSE_FILE=$oldFile
        $env:COMPOSE_PROJECT_NAME=$oldProject
    }
    return
}
docker @flags --network none $Image -m unittest -v $test
if ($LASTEXITCODE) { throw "020 $Stage verification failed" }
