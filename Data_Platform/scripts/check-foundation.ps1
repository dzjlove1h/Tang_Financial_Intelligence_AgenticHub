param([int]$Port = 18761)
$ErrorActionPreference = 'Stop'

function Read-MigrationStamp {
    $query = "SELECT applied_at::text FROM dp_meta.migrations WHERE name = '001_foundation.sql'"
    $result = docker compose exec -T db psql -XAt -v ON_ERROR_STOP=1 -U postgres -d platform -c $query
    if ($LASTEXITCODE -ne 0 -or -not $result) { throw 'Missing foundation migration' }
    return $result
}

$before = Read-MigrationStamp
docker compose run --rm --no-deps migrate
if ($LASTEXITCODE -ne 0) { throw 'Migration replay failed' }
if ((Read-MigrationStamp) -ne $before) { throw 'Migration replay changed existing data' }
$query = "SELECT has_schema_privilege('dp_app','data','USAGE') AND NOT has_schema_privilege('dp_app','dp_meta','USAGE') AND NOT has_schema_privilege('dp_app','public','CREATE') AND NOT has_schema_privilege('dp_app','data','CREATE')"
$boundary = docker compose exec -T db psql -XAt -v ON_ERROR_STOP=1 -U postgres -d platform -c $query
if ($LASTEXITCODE -ne 0 -or $boundary -ne 't') { throw 'Database privilege check failed' }
if ((Invoke-RestMethod "http://127.0.0.1:$Port/health").status -ne 'ready') { throw 'API unavailable' }
Write-Output "Foundation OK. Persisted migration stamp $before"
