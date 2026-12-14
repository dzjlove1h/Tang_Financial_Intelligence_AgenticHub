#requires -Version 7.4
# 020 G8. Standalone signed-in preview, using this workstation's pinned, pre-G configuration.
# No migration, worker, API replacement, alias on the application network or automatic restart.
[CmdletBinding()]
param([switch]$CheckOnly)
$ErrorActionPreference='Stop'
$OutputEncoding=[Text.UTF8Encoding]::new($false)
$root=(Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$image='tang-data-platform-api:020-g8-manual-ff860bcb77'
$name='tang-020-manual-api-1'
$network='tang-data-platform_default'
$baseline=(docker inspect tang-data-platform-api-1 | ConvertFrom-Json)[0]
if (!$baseline -or $baseline.Config.Image -ne 'tang-data-platform-api:020-no-ocr-502cbe75' -or
    $baseline.Image -ne 'sha256:5dca7ebf9da652a2d7f0cd6346b68058061ce672345d6e0c4eda5b92cd0cdcc1' -or
    $baseline.Config.Labels.'com.docker.compose.project' -ne 'tang-data-platform') {
    throw 'Check current API baseline before reusing settings'
}
$id=docker image inspect --format '{{.Id}}' $image
if ($LASTEXITCODE -or !$id) {throw 'Build the local, reviewed Dockerfile.manual image first'}
$allowed='PGHOST','PGDATABASE','PGUSER','PGPASSWORD','OBJECT_ENDPOINT','OBJECT_ACCESS_KEY','OBJECT_SECRET_KEY',
    'IDENTITY_DB_PASSWORD','DP_TTS_BASE_URL','DP_ENV','DP_MEMBER_SUMMARIES_PER_HOUR','SSL_CERT_FILE',
    'DP_AI_DEFAULT_MODEL','DP_AI_PROVIDERS_JSON','DP_AI_MINIMAX_API_KEY','DP_AI_MOONSHOT_API_KEY',
    'DP_GLM_ENABLED','DP_GLM_MODEL','DP_GLM_BASE_URL','GLM_API_KEY','DEEPSEEK_API_KEY','DP_VIDEO_ASR_MODEL'
$live=@{}
foreach($pair in $baseline.Config.Env){$key,$value=$pair -split '=',2; $live[$key]=$value}
if ($live.PGHOST -ne 'db' -or $live.PGUSER -ne 'dp_app' -or $live.DP_ENV -ne 'local' -or
    $live.DP_LOCAL_DEV_ENABLED -ne '1' -or $live.DP_LOCAL_DEV_MEMBER -notmatch '^([a-f0-9-]{36}/)[a-f0-9-]{36}$') {
    throw 'Requires the reviewed local membership and service role'
}
$mounts=@()
$targets='/tmp/local-ca.pem','/srv/app/speech.py','/srv/app/speech_stream.py','/srv/app/qwen_tts.py'
if (Compare-Object $targets @($baseline.Mounts.Destination)) {throw 'Unexpected mount targets'}
foreach($item in $baseline.Mounts) {
    $path=(Resolve-Path -LiteralPath $item.Source).Path
    if (!$path.StartsWith($root+[IO.Path]::DirectorySeparatorChar,[StringComparison]::OrdinalIgnoreCase) -or $item.RW) {
        throw 'Unexpected mount or write permission'
    }
    $mounts+=@('--mount',"type=bind,source=$path,target=$($item.Destination),readonly")
}
$prev=@{}
$launch=@('run','--pull','never','--network',$network,'--name',$name,'-d','-p','127.0.0.1:18766:8000')+$mounts
$read=@('run','--rm','-i','--pull','never','--network',$network,'-e','DP_G8_OPERATOR',
    '-e','PGOPTIONS=-c default_transaction_read_only=on -c statement_timeout=8000')
try {
    foreach($key in $allowed+'DP_G8_OPERATOR') {
        $prev[$key]=[Environment]::GetEnvironmentVariable($key,'Process')
        if($key -eq 'DP_G8_OPERATOR'){$env:DP_G8_OPERATOR=$live.DP_LOCAL_DEV_MEMBER;continue}
        if(!$live.ContainsKey($key)){throw 'Missing profile setting'}
        [Environment]::SetEnvironmentVariable($key,$live[$key],'Process')
        $launch+=@('-e',$key)
        if($key -like 'PG*'){$read+=@('-e',$key)}
    }
    $read+=@($id,'python','-')
    $selection=@'
import os
from app.db import database
with database() as db:
    db.execute("SHOW transaction_read_only")
    if db.fetchone()["transaction_read_only"]!="on":
        raise SystemExit("not read only")
    for key in ("faf33966","981a3072","7b8a193b","3ac75d9a","d844a85f"):
        db.execute("""SELECT s.id AS source,c.id AS content FROM data.contents c
        JOIN data.sources s ON s.id=c.source_id JOIN data.content_versions v ON v.content_id=c.id
        JOIN data.retention_policies p ON p.source_id=s.id AND p.kind='summary' AND p.storage_allowed
        JOIN identity.memberships m ON m.org_id=s.org_id AND m.user_id=coalesce(s.owner_id,s.created_by)
        WHERE c.id BETWEEN %s::uuid AND %s::uuid AND v.version=1 AND c.status='active'
        AND m.status='active' AND m.role='admin' AND s.business_status='active' AND p.deepseek_summary_allowed
        AND (m.org_id::text || '/' || m.user_id::text)=%s AND data.body_visible(s.id,c.id,1)
        AND v.body_erased_at IS NULL LIMIT 2""",(key+"0"*24,key+"f"*24,os.environ["DP_G8_OPERATOR"]))
        rows=db.fetchall()
        if len(rows)!=1:raise SystemExit("check authorization")
        print(str(rows[0]["source"])+"/"+str(rows[0]["content"])+"/1")
'@
    $selected=@($selection | docker @read)
    if($LASTEXITCODE -or $selected.Count -ne 5 -or @($selected | Where-Object {$_ -notmatch '^([a-f0-9-]{36}/){2}1$'}).Count) {
        throw 'Review current source permissions and version selections'
    }
    $checks=@'
from app.ai_gateway import list_models
from app.main import app
from app.ai_media import require_manual
from fastapi import HTTPException
import os, shutil
if os.getenv("DP_LOCAL_DEV_MEMBER") or os.getenv("DP_LOCAL_DEV_ENABLED"):
    raise SystemExit("local identity must be disabled")
try:
    require_manual()
except HTTPException as error:
    if error.detail!="manual_cloud_disabled":
        raise
else:
    raise SystemExit("expected the cloud gate to be closed")
catalog=list_models()
models={i.id:i.input_modalities for i in catalog.items}
if (len(models)!=12 or catalog.default_model!="deepseek-flash" or
    models["deepseek-flash"]!=("text","image") or models["glm-5.3-flash"]!=("text","video") or
    len([p for p in app.openapi()["paths"] if "/analysis/manual" in p])!=8 or shutil.which("tesseract")):
    raise SystemExit("incomplete release")
print("G8 preflight passed. 12 manual models, 8 routes, paid dispatch disabled.")
'@
    $settings=@{
        DP_MM_MODE='manual_allowlist'; DP_MM_ALLOWLIST=($selected -join ',')
        DP_MM_ALLOW_PAID='false'; DP_MM_AUTO_UPGRADE='false'; DP_MM_NATIVE_VIDEO='false'
        DP_MM_MEDIA_API='false'; DP_MM_MAX_CALLS='4'; DP_MM_PREVIEW_TTS='local_qwen'
        DP_MM_EVIDENCE_TOOLS='off'; DP_MM_SEARCH_MANUAL='false'
        DP_MM_ARTICLE_CNY='0'; DP_MM_DAILY_CNY='0'
    }
    foreach($key in $settings.Keys){$launch+=@('-e',"$key=$($settings[$key])")}
    $verify=@('run','--rm','-i','--pull','never','--network','none')
    foreach($key in $allowed){$verify+=@('-e',$key)}
    $verify+=@($id,'python','-')
    $checks | docker @verify
    if($LASTEXITCODE) {throw 'Profile validation failed'}
    if($CheckOnly){return}
    if(Get-NetTCPConnection -LocalPort 18766 -State Listen -ErrorAction SilentlyContinue){throw 'Preview port in use'}
    $launch+=@($id,'sh','-c','cat /etc/ssl/certs/ca-certificates.crt /tmp/local-ca.pem > /tmp/summary-ca.pem && exec python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-access-log --no-proxy-headers')
    $new=docker @launch
    if($LASTEXITCODE -or $new -notmatch '^[a-f0-9]{64}$'){throw 'Failed to launch new preview'}
    try {
        # Docker Desktop can accept connections before Uvicorn is listening. Transport
        # resets are not handled by MaximumRetryCount. Only retry the local health GET.
        $ready=$false
        for ($attempt=0; $attempt -lt 12; $attempt++) {
            if ((docker inspect --format '{{.State.Running}}' $new) -ne 'true') {
                throw 'Preview process exited before readiness'
            }
            try {
                $health=Invoke-RestMethod 'http://127.0.0.1:18766/health' -TimeoutSec 3 -NoProxy -MaximumRedirection 0
                if ($health.status -eq 'ready') { $ready=$true; break }
            } catch [System.Net.Http.HttpRequestException], [System.IO.IOException], [System.Threading.Tasks.TaskCanceledException] {
                if ($attempt -eq 11) { throw }
            }
            Start-Sleep -Milliseconds 850
        }
        if(!$ready){throw 'Preview did not become ready'}
        $checks | docker exec -i $new python -
        if($LASTEXITCODE){throw 'Check deployed configuration'}
        $reply=Invoke-WebRequest 'http://127.0.0.1:18766/v1/ai/models' -SkipHttpErrorCheck -TimeoutSec 5 -NoProxy -MaximumRedirection 0
        if($reply.StatusCode -ne 401){throw 'Unauthenticated access not blocked'}
        Write-Output 'G8 preview ready on 127.0.0.1:18766. Server requires explicit sign-in.'
    } catch {
        # Only the newly created, exact container ID may be removed.
        if ((docker inspect --format '{{.Id}}' $name) -eq $new) {docker rm -f $new | Out-Null}
        throw
    }
} finally {
    foreach($key in $prev.Keys){[Environment]::SetEnvironmentVariable($key,$prev[$key],'Process')}
}
