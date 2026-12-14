#requires -Version 7.4
# 020 Local reader. No batch, model discovery or inference on startup.
[CmdletBinding()]
param(
    [switch]$CheckOnly,
    [ValidateSet('off','deepseek','deepseek_glm')][string]$XOnce='off',
    [switch]$ParallelReader
)
$ErrorActionPreference='Stop'
$OutputEncoding=[Text.UTF8Encoding]::new($false)
$root=(Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$image='tang-data-platform-api:020-live'
$name=if($ParallelReader){'tang-020-live-reader-2'}else{'tang-020-live-reader-1'}
$port=if($ParallelReader){18770}else{18769}
$network='tang-data-platform_default'
$baseline=(docker inspect tang-data-platform-api-1 | ConvertFrom-Json)[0]
if (!$baseline -or $baseline.Config.Image -ne 'tang-data-platform-api:020-no-ocr-502cbe75' -or
    $baseline.Image -ne 'sha256:5dca7ebf9da652a2d7f0cd6346b68058061ce672345d6e0c4eda5b92cd0cdcc1' -or
    $baseline.Config.Labels.'com.docker.compose.project' -ne 'tang-data-platform') {
    throw 'Check current API baseline before reusing settings'
}
$id=docker image inspect --format '{{.Id}}' $image
if ($LASTEXITCODE -or !$id) {throw 'Build the local, reviewed Dockerfile.live image first'}
$allowed='PGHOST','PGDATABASE','PGUSER','PGPASSWORD','OBJECT_ENDPOINT','OBJECT_ACCESS_KEY','OBJECT_SECRET_KEY',
    'IDENTITY_DB_PASSWORD','DP_ENV','DP_MEMBER_SUMMARIES_PER_HOUR','SSL_CERT_FILE',
    'DP_GLM_ENABLED','DP_GLM_MODEL','DP_GLM_BASE_URL','GLM_API_KEY','DEEPSEEK_API_KEY'
$live=@{}
foreach($pair in $baseline.Config.Env){$key,$value=$pair -split '=',2; $live[$key]=$value}
if ($live.PGHOST -ne 'db' -or $live.PGUSER -ne 'dp_app' -or $live.DP_ENV -ne 'local' -or
    $live.DP_LOCAL_DEV_ENABLED -ne '1' -or $live.DP_LOCAL_DEV_MEMBER -notmatch '^([a-f0-9-]{36}/)[a-f0-9-]{36}$') {
    throw 'Requires the reviewed local membership and service role'
}
if ($live.DP_GLM_MODEL -ne 'glm-5.3-flash' -or $live.DP_GLM_BASE_URL -ne 'https://open.bigmodel.cn/api/paas/v4' -or
    $live.SSL_CERT_FILE -ne '/tmp/summary-ca.pem' -or $live.DP_MEMBER_SUMMARIES_PER_HOUR -ne '30') {
    throw 'Unexpected provider or member quota'
}
$ca=@($baseline.Mounts | Where-Object { $_.Destination -eq '/tmp/local-ca.pem' })
if ($ca.Count -ne 1 -or $ca[0].RW) {throw 'Check the read-only certificate mount'}
$path=(Resolve-Path -LiteralPath $ca[0].Source).Path
if (!$path.StartsWith($root+[IO.Path]::DirectorySeparatorChar,[StringComparison]::OrdinalIgnoreCase)) {
    throw 'Unexpected certificate location'
}
$settings=@{
    DP_LIVE_SUMMARY='manual'; DP_LIVE_VIDEO='true'; DP_LIVE_READER_ACCOUNT=$live.DP_LOCAL_DEV_MEMBER
    DP_LIVE_X_ONCE=$XOnce
    DP_LIVE_READER_KEY=[Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
    DP_MM_MODE='off'; DP_MM_ALLOW_PAID='false'; DP_MM_AUTO_UPGRADE='false'
    DP_MM_NATIVE_VIDEO='false'; DP_MM_MEDIA_API='false'
    PYTHONDONTWRITEBYTECODE='1'
}
foreach ($key in $allowed) {
    if (!$live[$key]) {throw "Missing $key"}
    $settings[$key]=$live[$key]
}
$prev=@{}
$run=@('run','--pull','never','--read-only','--tmpfs','/tmp:rw,nosuid,nodev,noexec,size=2300m',
    '--security-opt','no-new-privileges','--cap-drop','ALL','--network',$network,
    '--mount',"type=bind,source=$path,target=/srv/local-ca.pem,readonly")
$checks=@'
import os
from app.live_reader import app, health
from app.db import database
assert len(app.routes) == 2 and health()['manual']
assert not os.getenv('DP_LOCAL_DEV_MEMBER') and not os.getenv('DP_AI_PROVIDERS_JSON')
with database() as db:
    db.execute('SET TRANSACTION READ ONLY')
    db.execute("""SELECT count(*) n FROM identity.memberships
        WHERE status='active' AND (org_id::text || '/' || user_id::text)=%s""",
        (os.environ['DP_LIVE_READER_ACCOUNT'],))
    assert db.fetchone()['n']==1
with database(identity=True) as db:
    db.execute('SET TRANSACTION READ ONLY')
    db.execute('SELECT 1 FROM identity.auth_limits LIMIT 0')
print("Reader preflight OK. No inference.")
'@
try {
    foreach ($key in $settings.Keys) {
        $prev[$key]=[Environment]::GetEnvironmentVariable($key,'Process')
        [Environment]::SetEnvironmentVariable($key,$settings[$key],'Process')
        $run+=@('-e',$key)
    }
    $prefix='cat /etc/ssl/certs/ca-certificates.crt /srv/local-ca.pem > /tmp/summary-ca.pem && exec python '
    $checks | docker @run --rm -i $id sh -c ($prefix+'-')
    if ($LASTEXITCODE) {throw 'Preflight failed'}
    if ($CheckOnly) {return}
    $launch=$run+@('--name',$name,'--restart','unless-stopped','-d','-p',"127.0.0.1:${port}:8000",
        $id,'sh','-c',($prefix+'-m uvicorn app.live_reader:app --host 0.0.0.0 --port 8000 --no-access-log --no-proxy-headers'))
    $new=docker @launch
    if ($LASTEXITCODE -or $new -notmatch '^[a-f0-9]{64}$') {throw 'Cannot start local reader. Check existing deployments.'}
    try {
        # Docker Desktop can accept connections before Uvicorn is listening. Transport
        # resets are not handled by MaximumRetryCount. Only retry the local health GET.
        $ready=$false
        for ($attempt=0; $attempt -lt 12; $attempt++) {
            if ((docker inspect --format '{{.State.Running}}' $new) -ne 'true') {
                throw 'Reader process exited before readiness'
            }
            try {
                $health=Invoke-RestMethod "http://127.0.0.1:$port/health" -TimeoutSec 3 -NoProxy -MaximumRedirection 0
                if ($health.status -eq 'ready' -and $health.manual -and !$health.persistent) { $ready=$true; break }
            } catch [System.Net.Http.HttpRequestException], [System.IO.IOException], [System.Threading.Tasks.TaskCanceledException] {
                if ($attempt -eq 11) { throw }
            }
            Start-Sleep -Milliseconds 850
        }
        if(!$ready){throw 'Reader did not become ready'}
        Write-Output "Live reader ready on 127.0.0.1:$port. No model called."
    } catch {
        # Only the newly created, exact container ID may be removed.
        if ((docker inspect --format '{{.Id}}' $name) -eq $new) {docker rm -f $new | Out-Null}
        throw
    }
} finally {
    foreach($key in $prev.Keys){[Environment]::SetEnvironmentVariable($key,$prev[$key],'Process')}
}
