param([string]$BaseUrl = 'http://127.0.0.1:18761')
$ErrorActionPreference = 'Stop'
$org = 'acceptance-narration-' + [guid]::NewGuid()
. (Join-Path $PSScriptRoot 'local-api.ps1')
$actor = New-Member 'Narration author' 'member'
$reader = New-Member 'Other member' 'member'
$sid = (Request POST sources $actor @{platform='wechat';scope='personal';display_name='李明'}).id
$doc = @{platform='wechat';source_ref=$sid;title='市场观察';external_content_id='narration-fixture';
    published_at='2026-12-10T01:30:00Z';body_text='成交回暖。';retention_basis='自有测试材料'}
$null = Request POST "sources/$sid/inputs" $actor @{operation_id=[guid]::NewGuid();document=$doc}
$null = Request POST "sources/$sid/sync" $actor @{operation_id=[guid]::NewGuid()}
$id = (Request GET contents $actor).items[0].id
$null = Request PUT "sources/$sid/retention/audio" $actor @{storage_allowed=$true;basis='自有测试材料'}
$check = @'
import hashlib
import sys
from app.db import database

content_id, job_id = sys.argv[1:]
with database() as cursor:
    cursor.execute(
        """SELECT data.speech_narration(%s,1,'article','with_intro','zh-CN') AS narration,
                  data.speech_narration(%s,1,'article','plain','zh-CN') AS plain,
                  input_sha256 FROM data.speech_jobs WHERE id=%s""",
        (content_id, content_id, job_id),
    )
    row = cursor.fetchone()
assert row["plain"] == "成交回暖。", row
assert row["narration"] == "来源，微信公众号。作者，李明。发布时间，2026年12月10日9点30分。标题，市场观察。正文，成交回暖。", row
assert row["input_sha256"] == hashlib.sha256(row["narration"].encode()).hexdigest()
'@
$path = "contents/$id/versions/1/speech"
$payload = @{text_source='article';voice='Serena';format='with_intro'}
$queuedAt = [Diagnostics.Stopwatch]::StartNew()
$job = Request POST $path $actor $payload 202
$duplicate = Request POST $path $actor $payload 202
if ($job.job_id -ne $duplicate.job_id) { throw 'Narration was queued twice' }
$check | docker compose exec -T api python - $id $job.job_id
if ($LASTEXITCODE) { throw 'Narration input does not match authorized content' }
$deadline = [datetime]::UtcNow.AddMinutes(3)
do {
    $status = Request GET "$path/jobs/$($job.job_id)" $actor
    if ($status.status -in ('failed','revoked')) { throw "Narration failed: $($status.error_code)" }
    if ($status.status -eq 'succeeded') { break }
    Start-Sleep -Seconds 2
} while ([datetime]::UtcNow -lt $deadline)
if ($status.status -ne 'succeeded' -or $status.format -ne 'with_intro') { throw 'Narration did not complete' }
$queuedAt.Stop()
$cached = Request POST $path $actor $payload
if (!$cached.cached -or $cached.asset_id -ne $status.asset_id) { throw 'Narration was not reused' }
$downloadTime = [Diagnostics.Stopwatch]::StartNew()
$audio = Invoke-WebRequest ($BaseUrl + $cached.playback_url) -Headers $actor
$downloadTime.Stop()
if ([Text.Encoding]::ASCII.GetString($audio.Content,0,4) -ne 'fLaC') { throw 'Expected FLAC narration' }
$ranged = Invoke-WebRequest ($BaseUrl + $cached.playback_url + '?encoding=wav') -Headers @{
    Authorization=$actor.Authorization; Range='bytes=0-63'
}
if ($ranged.StatusCode -ne 206 -or [Text.Encoding]::ASCII.GetString($ranged.Content,0,4) -ne 'RIFF') {
    throw 'Expected seekable WAV narration'
}
$null = Request GET "$path/$($cached.asset_id)" $reader $null 404
Write-Output 'PASS full narration text, queue deduplication, cached FLAC, ranged WAV and scoped access'
Write-Output ("TIMING narration queue and synthesis {0} ms, cached FLAC download {1} ms" -f $queuedAt.ElapsedMilliseconds,$downloadTime.ElapsedMilliseconds)
