param([string]$BaseUrl='http://127.0.0.1:18761', [switch]$Browser)
$ErrorActionPreference='Stop'
$org='acceptance-'+[guid]::NewGuid()
. (Join-Path $PSScriptRoot 'local-api.ps1')
$actor=New-Member 'Listener' 'member'
$other=New-Member 'Another listener' 'member'
$sid=(Request POST sources $actor @{platform='x';scope='personal';display_name='Speech fixture'}).id
function Add-Version($text) {
    $doc=@{platform='x';source_ref=$sid;external_content_id='speech-fixture';body_text=$text;retention_basis='自有测试材料'}
    $null=Request POST "sources/$sid/inputs" $actor @{operation_id=[guid]::NewGuid();document=$doc}
    $null=Request POST "sources/$sid/sync" $actor @{operation_id=[guid]::NewGuid()}
}
Add-Version '这是财经新闻的有声测试。'
$id=(Request GET contents $actor).items[0].id
$path="contents/$id/versions/1/speech"
$null=Request POST $path $actor @{} 404
$policy=@{storage_allowed=$true;retention_days=7;basis='自有语音材料'}
$null=Request PUT "sources/$sid/retention/audio" $actor $policy
$a=Request POST $path $actor @{}
$b=Request POST $path $actor @{}
if ($a.cached -or !$b.cached -or $a.object_id -ne $b.object_id -or $a.duration_seconds -le 0) {throw 'Speech cache failed'}
$play="$path/$($a.id)"
$audio=Invoke-WebRequest "$BaseUrl/v1/$play" -Headers $actor
if ([Text.Encoding]::ASCII.GetString($audio.Content,0,4) -ne 'RIFF') {throw 'Expected WAV audio'}
if ($Browser) {
    @{url="$BaseUrl/v1/$play";authorization=$actor.Authorization} | ConvertTo-Json -Compress | node (Join-Path $PSScriptRoot 'check-playback.cjs')
    if ($LASTEXITCODE) {throw 'Browser did not play speech'}
}
$null=Request GET $play $other $null 404
$c=Request POST $path $actor @{regenerate=$true}
$d=Request POST $path $actor @{voice='alternate'}
if ($c.cached -or $a.object_id -eq $c.object_id -or $d.id -eq $a.id) {throw 'Regeneration or voice selection failed'}
Add-Version '这是第二版。'
$e=Request POST "contents/$id/versions/2/speech" $actor @{}
if ($e.id -eq $a.id -or $e.cached) {throw 'New version reused stale speech'}
$failure = @'
import sys
from uuid import UUID
from unittest.mock import patch
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from app.auth import current_actor
from app.contents import read
from app.speech import generate, SpeechRequest
token, content_id = sys.stdin.read().strip().split()
actor = current_actor(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token))
with patch("app.speech.subprocess.run", side_effect=OSError):
    try:
        generate(UUID(content_id), 2, SpeechRequest(regenerate=True), actor)
    except HTTPException as exc:
        assert exc.status_code == 503
    else:
        raise AssertionError("Expected a synthesis error")
assert read(UUID(content_id), actor, 2)["body_text"]
'@
($actor.Authorization.Substring(7) + " " + $id) | docker compose exec -T api python -c $failure
if ($LASTEXITCODE) {throw 'Failed synthesis blocked reading'}
$policy.storage_allowed=$false
$null=Request PUT "sources/$sid/retention/audio" $actor $policy
$null=Request GET $play $actor $null 404
$null=Request POST $path $actor @{} 404
if (!(Request GET "contents/$id" $actor).body_text) {throw 'Text unreadable after failed request'}
$policy.storage_allowed=$true
$policy.export_allowed=$true
$null=Request PUT "sources/$sid/retention/audio" $actor $policy
$f=Request POST "contents/$id/versions/2/speech" $actor @{regenerate=$true}
$null=Request PUT "sources/$sid/retention/body" $actor @{storage_allowed=$false;basis='撤销正文'}
$null=Request GET "sources/$sid/objects/$($f.object_id)" $actor $null 404
$null=Request GET "contents/$id/versions/2/speech/$($f.id)" $actor $null 404
Write-Output "PASS authenticated WAV playback, cache, voices and versions, generation failure, regeneration and withdrawal ($($a.duration_seconds)s)"
