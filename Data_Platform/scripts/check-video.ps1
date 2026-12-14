# Run only the requested stage, with local tools and synthetic inputs.
param(
    [Parameter(Mandatory)][ValidateSet('C1','C2','C3','C4','C5','C6')][string]$Stage,
    [string]$Image='tang-data-platform-media:dev'
)
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
$test='tests.check_video_'+$Stage.ToLowerInvariant()
$flags=@('run','--rm','--pull','never','--entrypoint','python','-w','/srv',
    '-e','PYTHONDONTWRITEBYTECODE=1','-e','OMP_THREAD_LIMIT=1',
    '-v',"$root/app:/srv/app:ro",'-v',"$root/tests:/srv/tests:ro")
if ($Stage -in 'C2','C6') {
    $model=(Resolve-Path -LiteralPath "$root/.local/models/paraformer-zh-onnx").Path
    $flags+=@('-v',"${model}:/models/paraformer:ro")
}
if ($Stage -eq 'C6') {
    $group='dp-video-tests-'+[guid]::NewGuid().ToString('N')
    $db="$group-db"
    docker network create --internal $group
    if ($LASTEXITCODE) { throw 'Cannot create private network' }
    try {
        docker run --pull never --rm -d --network $group --network-alias db --name $db --tmpfs /var/lib/postgresql/data -e POSTGRES_DB=platform -e POSTGRES_HOST_AUTH_METHOD=trust postgres:16.16-bookworm
        if ($LASTEXITCODE) { throw 'Cannot create transient database' }
        $until=(Get-Date).AddSeconds(90)
        do {
            Start-Sleep -Seconds 1
            docker exec $db pg_isready -h 127.0.0.1 -U postgres -d platform -q
            if ((Get-Date) -gt $until) { throw 'Transient database timeout' }
        } while ($LASTEXITCODE)
        $flags+=@('--network',$group,'-v',"$root/database/migrations:/srv/database/migrations:ro",
            '-e','PGHOST=db','-e','PGDATABASE=platform','-e','PGUSER=postgres','-e','DP_ENV=local',
            '-e','APP_DB_PASSWORD=fixture','-e','IDENTITY_DB_PASSWORD=fixture','-e','DP_VIDEO_TEST_ISOLATED=1')
        docker @flags $Image -m app.migrate
        if ($LASTEXITCODE) { throw 'Migrations failed' }
        docker @flags $Image -m unittest -v $test tests.check_local_evidence tests.check_video_c2.AudioCheck.test_offline_paraformer_synthetic_voice
        if ($LASTEXITCODE) { throw 'Video integration failed' }
    } finally {
        docker stop --timeout 10 $db
        docker network rm $group
    }
    return
}
docker @flags --network none $Image -m unittest -v $test
if ($LASTEXITCODE) { throw "020 $Stage verification failed" }
