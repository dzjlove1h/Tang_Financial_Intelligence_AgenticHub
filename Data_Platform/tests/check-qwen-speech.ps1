param([string]$BaseUrl = 'http://127.0.0.1:18761', [switch]$Browser)
$ErrorActionPreference = 'Stop'
$org = 'acceptance-qwen-' + [guid]::NewGuid()
. (Join-Path $PSScriptRoot 'local-api.ps1')
$admin = New-Member 'Speech administrator' 'admin'
$actor = New-Member 'Speech author' 'member'
$reader = New-Member 'Other member' 'member'
$model = 'speech/models/qwen3-tts'
$settings = Request GET $model $actor
if (($settings.voices.id -join ',') -ne 'Vivian,Serena,Uncle_Fu,Dylan') { throw 'Unexpected voice catalog' }
$null = Request PUT $model $actor @{enabled=$false} 403

$sid = (Request POST sources $actor @{platform='x';scope='personal';display_name='Qwen speech fixture'}).id
$doc = @{platform='x';source_ref=$sid;external_content_id='speech-fixture';body_text='这是一篇财经语音测试。';retention_basis='自有测试材料'}
$null = Request POST "sources/$sid/inputs" $actor @{operation_id=[guid]::NewGuid();document=$doc}
$null = Request POST "sources/$sid/sync" $actor @{operation_id=[guid]::NewGuid()}
$id = (Request GET contents $actor).items[0].id
$path = "contents/$id/versions/1/speech"
$request = @{text_source='article';voice='Vivian'}
$null = Request POST $path $actor $request 404
$null = Request PUT "sources/$sid/retention/audio" $actor @{storage_allowed=$true;export_allowed=$true;retention_days=7;basis='自有语音材料'}
$null = Request PUT "sources/$sid/retention/body" $actor @{storage_allowed=$true;basis='自有测试正文'}
$null = Request PUT "sources/$sid/retention/summary" $actor @{storage_allowed=$true;deepseek_summary_allowed=$true;basis='自有摘要'}
$null = Request POST $path $actor @{text_source='summary';voice='Serena'} 409
$null = Request POST $path $actor @{text_source='article';voice='Ryan'} 422
$null = Request PUT $model $admin @{enabled=$false}
$null = Request POST $path $actor $request 409
$null = Request PUT $model $admin @{enabled=$true}

function Wait-Job($Job) {
    $deadline = [datetime]::UtcNow.AddMinutes(3)
    do {
        $result = Request GET "$path/jobs/$($Job.job_id)" $actor
        if ($result.status -eq 'succeeded') { return $result }
        if ($result.status -in ('failed','revoked')) { throw "Speech job failed: $($result.error_code)" }
        Start-Sleep -Milliseconds 650
    } while ([datetime]::UtcNow -lt $deadline)
    throw 'Speech job did not finish before the deadline'
}

$queued = Request POST $path $actor $request 202
$duplicate = Request POST $path $actor $request 202
if ($duplicate.job_id -ne $queued.job_id) { throw 'Duplicate task was queued' }
$body = Wait-Job $queued
$cached = Request POST $path $actor $request
if (!$cached.cached -or $cached.asset_id -ne $body.asset_id -or $cached.duration_seconds -le 0) { throw 'Article audio was not reused' }
$audio = Invoke-WebRequest ($BaseUrl + $body.playback_url) -Headers $actor
if ([Text.Encoding]::ASCII.GetString($audio.Content,0,4) -ne 'fLaC') { throw 'Expected stored FLAC' }
if ($Browser) {
    @{url=($BaseUrl + $body.playback_url);authorization=$actor.Authorization} | ConvertTo-Json -Compress | node (Join-Path $PSScriptRoot 'check-playback.cjs')
    if ($LASTEXITCODE) { throw 'Browser did not play Qwen speech' }
}
$null = Request GET "$path/$($body.asset_id)" $reader $null 404
$null = Request GET "$path/jobs/$($queued.job_id)" $reader $null 404

$runId = [guid]::NewGuid()
# Match migration 029. Use the actual version's authorized input fingerprint without a paid model call.
$sql = @"
INSERT INTO data.content_processing_runs(id,content_id,input_content_version,model_name,prompt_version,processing_status)
VALUES('$runId','$id',1,'deepseek-flash','speech-test','succeeded');
INSERT INTO data.content_summaries(run_id,summary,keywords,category,tags,entities,viewpoints,input_fingerprints)
SELECT '$runId','摘要播报实测。','{}','其他','{}','{}','{}',fingerprints
FROM data.summary_material('$id',1,true) WHERE cardinality(fingerprints)>0;
"@
$sql | docker compose exec -T db psql -Xq -v ON_ERROR_STOP=1 -U postgres -d platform
if ($LASTEXITCODE) { throw 'Could not create isolated summary fixture' }
$summary = Wait-Job (Request POST $path $actor @{text_source='summary'} 202)
if ($summary.voice -ne 'Serena' -or $summary.asset_id -eq $body.asset_id) { throw 'Summary and article assets collided' }
$cachedSummary = Request POST $path $actor @{text_source='summary'}
if (!$cachedSummary.cached -or $cachedSummary.asset_id -ne $summary.asset_id) { throw 'Summary audio was not reused' }
$null = Request GET "sources/$sid/objects/$($cachedSummary.object_id)" $actor $null 404

$voices = foreach ($voice in 'Uncle_Fu','Dylan') {
    Request POST $path $actor @{text_source='article';voice=$voice} 202
}
$extra = foreach ($job in $voices) { Wait-Job $job }
if (@((@($body.asset_id) + @($extra.asset_id)) | Sort-Object -Unique).Count -ne 3) { throw 'Voices did not produce separate assets' }

$cleanupCheck = @'
import sys
import time
from urllib.error import HTTPError
from urllib.request import urlopen
from app.db import database

job_ids = tuple(sys.argv[1:])
deadline = time.monotonic() + 25
while True:
    with database() as cursor:
        cursor.execute(
            "SELECT job_id,provider_url,task_id,cleaned_at FROM data.speech_provider_tasks "
            "WHERE job_id IN %s", (job_ids,),
        )
        rows = cursor.fetchall()
    if {row["job_id"] for row in rows} == set(job_ids) and all(row["cleaned_at"] for row in rows):
        break
    if time.monotonic() >= deadline:
        raise AssertionError("Qwen task cleanup was not recorded for every test job")
    time.sleep(0.5)
for row in rows:
    task = row["task_id"].replace("-", "")
    base = row["provider_url"]
    for suffix in ("", "/audio"):
        try:
            with urlopen(f"{base}/tts/tasks/{task}{suffix}", timeout=5):
                raise AssertionError("Generated Qwen task or WAV still exists")
        except HTTPError as exc:
            assert exc.code == 404, exc.code
print(f"PASS Qwen removed {len(rows)} source tasks and WAVs after archiving")
'@
$jobIds = @($queued.job_id, $summary.job_id) + @($voices.job_id)
$cleanupCheck | docker compose exec -T speech-worker python - @jobIds
if ($LASTEXITCODE) { throw 'Qwen cleanup verification failed' }

$null = Request PUT $model $admin @{enabled=$false}
$null = Request POST $path $actor (@{text_source='article';voice='Vivian';regenerate=$true}) 409
$null = Invoke-WebRequest ($BaseUrl + $body.playback_url) -Headers $actor
$null = Request PUT "sources/$sid/retention/summary" $actor @{storage_allowed=$false;basis='撤销摘要'}
$null = Request GET "$path/$($summary.asset_id)" $actor $null 404
$null = Invoke-WebRequest ($BaseUrl + $body.playback_url) -Headers $actor
$offlineCheck = @'
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import URLError
from app.qwen_tts import render

os.environ['DP_TTS_BASE_URL'] = 'http://127.0.0.1:1'
with TemporaryDirectory() as tmp:
    path = Path(tmp) / 'speech.flac'
    try:
        render('离线连接检查。', 'zh-CN', 'Serena', path, lambda: None, lambda *_: None)
    except URLError:
        assert not path.exists()
    else:
        raise AssertionError('Expected provider connection error')
'@
$offlineCheck | docker compose exec -T api python -
if ($LASTEXITCODE) { throw 'Provider connection error was not preserved' }
Write-Output 'PASS local Qwen, article and summary, four voices, queue deduplication, FLAC archive, model switch and scoped playback'
