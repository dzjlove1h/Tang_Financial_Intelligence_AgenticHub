param([string]$BaseUrl = 'http://127.0.0.1:18761', [switch]$Browser)
$ErrorActionPreference = 'Stop'
$org = 'acceptance-listen-media-' + [guid]::NewGuid()
. (Join-Path $PSScriptRoot 'local-api.ps1')
$actor = New-Member 'Media author' 'member'
$sid = (Request POST sources $actor @{platform='wechat';scope='personal';display_name='验收编辑'}).id
foreach ($kind in 'body','summary','audio','image','video','transcript') {
    $policy = @{storage_allowed=$true;basis='自有测试材料'}
    if ($kind -eq 'summary') { $policy.deepseek_summary_allowed = $true }
    $null = Request PUT "sources/$sid/retention/$kind" $actor $policy
}
foreach ($key in 'image-only','video','with-image','poster-only') {
    $fixtureText = if ($key -in 'video','with-image') { '这是可读正文。' } else { '' }
    $doc = @{platform='wechat';source_ref=$sid;title=$key;body_text=$fixtureText;source_url="https://example.org/$key";
        external_content_id=$key;retention_basis='自有测试材料'}
    $null = Request POST "sources/$sid/inputs" $actor @{operation_id=[guid]::NewGuid();document=$doc}
}
$null = Request POST "sources/$sid/sync" $actor @{operation_id=[guid]::NewGuid()}
$dataSetup = @'
import sys
from unittest.mock import patch

from app.db import database
from app.enrichment import Analysis, CloudAnalysis, process_one, queue_summary
from app.listen_preparation import queue_summary_speech, queue_transcripts

source_id = sys.argv[1]
with database() as cursor:
    cursor.execute("SELECT title,id FROM data.contents WHERE source_id=%s", (source_id,))
    contents = {r["title"]: r["id"] for r in cursor.fetchall()}
    fixtures = (("image-only", "image", "image-0"), ("video", "video", "video-0"),
                ("with-image", "image", "image-0"), ("poster-only", "image", "poster-0"))
    for title, kind, object_name in fixtures:
        id = contents[title]
        cursor.execute("""INSERT INTO data.content_objects(content_id,version,kind,object_key,status)
                        VALUES (%s,1,%s,%s,'ready')""", (id, kind, f"test/{id}/{object_name}"))
    queue_transcripts(cursor)
    cursor.execute("""SELECT o.kind FROM data.content_transcripts t JOIN data.content_objects o
                    ON t.object_id=o.id WHERE o.content_id=ANY(%s::uuid[])""", (list(contents.values()),))
    assert [row["kind"] for row in cursor.fetchall()] == ["video"], "Expect video only"
    # Earlier authorized image results must remain usable without a running OCR engine.
    cursor.execute(
        """INSERT INTO data.content_transcripts
            (object_id,model_name,input_content_version,transcript,processing_status)
            SELECT id,'legacy-ocr-fixture',1,'营业收入增长。','succeeded'
            FROM data.content_objects WHERE content_id=%s AND kind='image'""",
        (contents["image-only"],),
    )
    assert cursor.rowcount == 1
    # 034 requires an explicit version. Never select another fixture from the global queue.
    cursor.execute("SELECT digest FROM data.summary_candidate(%s,1)", (contents["image-only"],))
    digest = cursor.fetchone()["digest"]
    assert digest
    run = queue_summary(cursor, contents["image-only"], 1, digest)["id"]
with database() as cursor:
    cursor.execute("SELECT pg_advisory_xact_lock(731022)")
    summary = Analysis(summary="收入提升。", keywords=[], category="其他", tags=[], entities=[], viewpoints=[])
    with patch("app.enrichment.analyze_deepseek", return_value=CloudAnalysis(summary, "synthetic", 20)) as analyze:
        assert process_one(str(run))
        analyze.assert_called_once()
        assert analyze.call_args.args[0].endswith("营业收入增长。")
    queue_summary_speech(cursor)
    assert not queue_summary_speech(cursor)
    cursor.execute(
        """SELECT voice,background,text_source,narration_format FROM data.speech_jobs
           WHERE content_id=%s ORDER BY voice""", (contents["image-only"],)
    )
    jobs = cursor.fetchall()
    assert [row["voice"] for row in jobs] == ["Dylan", "Serena", "Uncle_Fu", "Vivian"], jobs
    assert all(row["background"] and row["text_source"] == "summary"
               and row["narration_format"] == "with_intro" for row in jobs), jobs
    cursor.execute(
        """UPDATE data.speech_jobs SET status='failed',finished_at=now(),error_code='tts_timeout'
           WHERE content_id=%s AND voice='Dylan' AND status='queued' RETURNING id""",
        (contents["image-only"],),
    )
    failed = cursor.fetchone()["id"]
    assert not queue_summary_speech(cursor), "Recent failures must cool down"
    cursor.execute(
        "UPDATE data.speech_jobs SET finished_at=now()-interval '2 minutes' WHERE id=%s",
        (failed,),
    )
    assert queue_summary_speech(cursor), "A missing voice should be queued after cooldown"
    assert not queue_summary_speech(cursor), "The retry should use a single queue entry"
'@
$dataSetup | docker compose exec -T api python - $sid
if ($LASTEXITCODE) { throw 'Media summary preparation failed' }
$feed = (Request GET 'contents?listen=true' $actor).items
$items = @{}
foreach ($item in $feed) { $items[$item.title]=$item }
if ($items['video'].listen.fallback_reason -ne 'video' -or
    $items['image-only'].listen.fallback_reason -ne 'image_only' -or
    $items['poster-only'].listen.mode -ne 'unavailable' -or
    $items['with-image'].listen.mode -ne 'article') { throw 'Incorrect media classification' }
$path = "contents/$($items['image-only'].id)/versions/1"
$deadline = [datetime]::UtcNow.AddMinutes(12)
do {
    $story = Request GET $path $actor
    if ($story.listen.fallback_ready) { break }
    Start-Sleep -Seconds 4
} while ([datetime]::UtcNow -lt $deadline)
if (!$story.listen.fallback_ready -or $story.listen.ready_voices.Count -ne 4) { throw 'Not all four speech assets were prepared' }
foreach ($voice in 'Vivian','Serena','Uncle_Fu','Dylan') {
    $cache = Request POST "$path/speech" $actor @{text_source='summary';format='with_intro';voice=$voice}
    if (!$cache.cached) { throw "Missing prepared voice $voice" }
    $prompt = Invoke-WebRequest "$BaseUrl/v1/speech/prompts/media-summary/$voice" -Headers $actor
    if ([Text.Encoding]::ASCII.GetString($prompt.Content,0,4) -ne 'fLaC') { throw "Missing prompt $voice" }
}
if ($Browser) {
    @{upstream=$BaseUrl;authorization=$actor.Authorization;title='image-only'} | ConvertTo-Json -Compress |
        node (Join-Path $PSScriptRoot '../../Knowledge&Community/tests/mobile/live-listen.mjs')
    if ($LASTEXITCODE) { throw 'Authenticated mobile playback failed' }
}
$refreshCheck = @'
import sys

from app.db import database
from app.listen_preparation import queue_summary_speech
from app.qwen_tts import MODEL, VOICES

id = sys.argv[1]
with database() as cursor:
    cursor.execute("SELECT pg_advisory_xact_lock(731022)")
    cursor.execute("SAVEPOINT refresh_fixture")
    cursor.execute(
        """UPDATE data.content_summaries a SET summary='该版本的摘要已重新生成。'
           FROM data.summary_view(%s,1) r WHERE a.run_id=r.published_id""", (id,),
    )
    assert cursor.rowcount == 1
    cursor.execute("SELECT data.listen_status(%s,1,%s,%s) AS listen", (id, MODEL, list(VOICES)))
    result = cursor.fetchone()["listen"]
    assert not result["fallback_ready"] and result["ready_voices"] == [], result
    assert queue_summary_speech(cursor)
    cursor.execute(
        """SELECT array_agg(voice ORDER BY voice) AS voices FROM data.speech_jobs
           WHERE content_id=%s AND narration_format='with_intro' AND status='queued'""", (id,),
    )
    assert cursor.fetchone()["voices"] == sorted(VOICES)
    cursor.execute("ROLLBACK TO SAVEPOINT refresh_fixture")
print("PASS updated summary invalidates all four cached voices and enqueues replacements")
'@
$refreshCheck | docker compose exec -T api python - $items['image-only'].id
if ($LASTEXITCODE) { throw 'Updated summary did not schedule new audio' }
$null = Request PUT "sources/$sid/retention/transcript" $actor @{storage_allowed=$false;basis='撤销授权测试'}
$withdrawn = Request GET $path $actor
if ($withdrawn.listen.fallback_ready -or $withdrawn.summary_status -ne 'unprocessed') { throw 'Revoked transcript remained readable' }
$null = Request GET "$path/speech/$($cache.asset_id)" $actor $null 404
Write-Output 'PASS versioned media classification, transcript summary, bounded voice retry, all prepared voices, prompt audio and revocation'
