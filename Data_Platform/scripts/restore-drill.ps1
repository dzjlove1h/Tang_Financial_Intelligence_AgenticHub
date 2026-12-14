#requires -Version 7.4
param([Parameter(Mandatory)][string]$Backup)
$ErrorActionPreference='Stop'
$folder=(Resolve-Path -LiteralPath $Backup).Path
$hashes=Get-Content -Raw -LiteralPath (Join-Path $folder 'complete.json') | ConvertFrom-Json -AsHashtable
foreach ($name in 'database.dump','manifest.json') {
    if ((Get-FileHash -LiteralPath (Join-Path $folder $name)).Hash -ne $hashes[$name]) { throw "Checksum mismatch: $name" }
}
$project='tang-restore-'+[guid]::NewGuid().ToString('N').Substring(0,12)
$timer=[Diagnostics.Stopwatch]::StartNew()
try {
    docker compose -p $project up -d --wait db objects
    if ($LASTEXITCODE) {throw 'Could not start isolated services'}
    docker compose -p $project exec -T db psql -v ON_ERROR_STOP=1 -U postgres -d platform -c 'CREATE ROLE dp_app LOGIN; CREATE ROLE id_app LOGIN; CREATE ROLE kn_owner NOLOGIN NOINHERIT; CREATE ROLE kn_app LOGIN NOINHERIT'
    if ($LASTEXITCODE) {throw 'Could not recreate application role'}
    docker compose -p $project cp (Join-Path $folder 'database.dump') db:/tmp/restore.dump
    if ($LASTEXITCODE) {throw 'Copy failed'}
    docker compose -p $project exec -T db pg_restore --single-transaction --exit-on-error -U postgres -d platform /tmp/restore.dump
    if ($LASTEXITCODE) {throw 'Isolated pg_restore failed'}
    docker compose -p $project run -T --rm --no-deps -v "${folder}:/backup:ro" migrate python -m app.backup restore-objects
    if ($LASTEXITCODE) {throw 'Cross-store verification failed'}
    Write-Output ("Restore verified in {0:N1} seconds" -f $timer.Elapsed.TotalSeconds)
} finally {
    # Only this invocation's isolated stacks and disposable restored copies are removed.
    docker compose -p $project down -v
}
