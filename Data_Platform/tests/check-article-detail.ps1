param([string]$BaseUrl = 'http://127.0.0.1:18761')
$ErrorActionPreference = 'Stop'
$org = 'acceptance-article-v2-' + [guid]::NewGuid()
. (Join-Path $PSScriptRoot 'local-api.ps1')
$actor = New-Member 'Article reader' 'member'
$other = New-Member 'Other article reader' 'member'
$source = (Request POST sources $actor @{
    platform='xiaohongshu'; scope='personal'; display_name='Article v2 fixture'
}).id

function Import-Article($body) {
    $null = Request POST "sources/$source/inputs" $actor @{
        operation_id=[guid]::NewGuid()
        document=@{source_ref=$source;platform='xiaohongshu';external_content_id='article-v2-fixture';
            title='Article v2 fixture';body_text=$body;source_url='https://example.org/article';
            retention_basis='自有验收数据'}
    }
    $null = Request POST "sources/$source/sync" $actor @{operation_id=[guid]::NewGuid()}
}

function Read-V2($path, $headers, $status = 200) {
    $response = Invoke-WebRequest -Uri ($BaseUrl + $path) -Headers $headers -SkipHttpErrorCheck
    if ($response.StatusCode -ne $status) { throw "GET $path expected $status got $($response.StatusCode)" }
    return $response
}

$text = "First paragraph.`n`nSecond paragraph."
Import-Article $text
$item = (Request GET 'contents' $actor).items[0]
$path = "/v2/contents/$($item.id)"
$policy = @{storage_allowed=$true;export_allowed=$false;basis='自有验收数据'}
foreach ($kind in 'image','video') {
    $null = Request PUT "sources/$source/retention/$kind" $actor $policy
}
$image = @{content_id=$item.id; version=1; kind='image'; media_type='image/png';
    data='iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aP1sAAAAASUVORK5CYII='}
$video = @{content_id=$item.id; version=1; kind='video'; media_type='video/mp4';
    data='AAAAGGZ0eXBtcDQyAAAAAG1wNDJpc29t'}
$null = Request POST "sources/$source/objects" $actor $image
$null = Request POST "sources/$source/objects" $actor $video
$null = Request POST "sources/$source/objects" $actor @{
    content_id=$item.id; version=1; kind='video'; source_url='https://example.org/original-video'
}
$detail = (Read-V2 $path $actor).Content | ConvertFrom-Json
if ($detail.body_text -ne $text -or ($detail.content_blocks.type -join ',') -ne 'paragraph,paragraph,image,video,video' -or
    ($detail.content_blocks[0..1].id -join ',') -ne 'p1,p3') { throw 'Version 1 content blocks do not match the stored article' }
$videoBlock = $detail.content_blocks | Where-Object { $_.type -eq 'video' -and $_.availability -eq 'ready' }
$refBlock = $detail.content_blocks | Where-Object availability -eq 'reference_only'
if (!$videoBlock.url -or !$refBlock -or $refBlock.url) { throw 'Incorrect video availability' }
$png = Read-V2 ($detail.content_blocks | Where-Object type -eq 'image').url $actor
if ($png.Headers['Content-Type'] -ne 'image/png' -or
    [Convert]::ToBase64String($png.Content) -ne $image.data) { throw 'Image download mismatch' }
$range = $actor.Clone()
$range.Range = 'bytes=4-7'
$partial = Read-V2 $videoBlock.url $range 206
if ($partial.Headers['Content-Range'] -notmatch '^bytes 4-7/' -or
    [Text.Encoding]::ASCII.GetString($partial.Content) -ne 'ftyp') { throw 'Video byte range mismatch' }
$range.Range = 'bytes=9999-'
$null = Read-V2 $videoBlock.url $range 416
$null = Read-V2 $path $other 404
$null = Read-V2 $videoBlock.url $other 404

Import-Article ''
$image.version = 2
$null = Request POST "sources/$source/objects" $actor $image
$latest = (Read-V2 $path $actor).Content | ConvertFrom-Json
if ($latest.version -ne 2 -or $latest.body_text -or $latest.content_blocks.Count -ne 1 -or
    $latest.content_blocks[0].type -ne 'image') { throw 'Media-only version was not returned' }
$null = Read-V2 "$path/versions/1" $actor
$null = Read-V2 ($videoBlock.url.Replace('/versions/1/','/versions/2/')) $actor 404
$legacy = Request GET "contents/$($item.id)/versions/1" $actor
if ($legacy.body_text -ne $text -or $legacy.paragraphs.Count -ne 2) { throw 'Existing reading endpoint changed' }

$policy.storage_allowed = $false
$null = Request PUT "sources/$source/retention/video" $actor $policy
$null = Read-V2 $videoBlock.url $actor 404
$historical = (Read-V2 "$path/versions/1" $actor).Content | ConvertFrom-Json
if ('video' -in $historical.content_blocks.type) { throw 'Revoked media remains listed' }
Write-Output 'PASS article v2 text and media, media-only detail, version isolation, permissions and video byte ranges'
