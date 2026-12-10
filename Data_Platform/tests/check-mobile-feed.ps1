param(
    [string]$MobileUrl = 'http://127.0.0.1:4173',
    [string]$LocalFeedUrl = 'http://127.0.0.1:18762',
    [string]$PlatformUrl = 'http://127.0.0.1:18761',
    [switch]$Images
)

$ErrorActionPreference = 'Stop'
if (-not $env:DP_MOBILE_FEED_KEY) { throw 'Set DP_MOBILE_FEED_KEY for this check.' }

function Read-Endpoint([string]$url, [int]$status = 200, [hashtable]$headers = @{}, [string]$method = 'GET') {
    $reply = Invoke-WebRequest -Uri $url -Method $method -Headers $headers -SkipHttpErrorCheck -TimeoutSec 8
    if ([int]$reply.StatusCode -ne $status) { throw "$method $url expected $status, got $($reply.StatusCode)" }
    return $reply.Content | ConvertFrom-Json
}

$headers = @{Authorization = "Bearer $env:DP_MOBILE_FEED_KEY"}
$null = Read-Endpoint "$PlatformUrl/v1/contents?limit=1" 401
$null = Read-Endpoint "$LocalFeedUrl/v1/contents?limit=1" 401
$null = Read-Endpoint "$LocalFeedUrl/v1/contents" 405 $headers 'POST'

$platforms = @('wechat', 'x', 'xiaohongshu', 'douyin')
$firstIds = @{}
$newest = @()
foreach ($platform in $platforms) {
    $endpoint = "$MobileUrl/v1/contents?platform=$platform&limit=20"
    $first = Read-Endpoint $endpoint
    if (!$first.items.Count -or @($first.items | Where-Object platform -ne $platform).Count) {
        throw "Expected stored $platform articles and no other platform in its filter."
    }
    if ($first.next_cursor) {
        $second = Read-Endpoint "$endpoint&cursor=$($first.next_cursor)"
        if (!$second.items.Count -or @($second.items.id | Where-Object { $_ -in $first.items.id }).Count) {
            throw "The $platform continuation is empty or duplicates a first-page article."
        }
    }
    $firstIds[$platform] = $first.items[0].id
    $newest += $first.items[0]
    $entry = @($first.items | Where-Object { $_.body_preview })[0]
    if (!$entry) { $entry = $first.items[0] }
    $detail = Read-Endpoint "$MobileUrl/v1/contents/$($entry.id)"
    if ($detail.id -ne $entry.id -or $detail.platform -ne $platform -or $detail.source_url -ne $entry.source_url) {
        throw "Stored $platform content did not match its detail."
    }
    if ([bool]$entry.body_preview -ne [bool]$detail.paragraphs.Count) {
        throw "The $platform card and detail disagree on body availability."
    }
}

$all = Read-Endpoint "$MobileUrl/v1/contents?limit=20"
$newestExpected = $newest | Sort-Object @{Expression = {[DateTimeOffset]$_.display_time}; Descending = $true}, @{Expression = {$_.id}; Descending = $true} | Select-Object -First 1
if ($all.items.Count -ne 20 -or $all.items[0].id -ne $newestExpected.id -or !$all.next_cursor) {
    throw 'The combined feed did not start with the newest available article.'
}
$allNext = Read-Endpoint "$MobileUrl/v1/contents?limit=20&cursor=$($all.next_cursor)"
if (!$allNext.items.Count -or @($allNext.items.id | Where-Object { $_ -in $all.items.id }).Count) {
    throw 'Combined feed continuation is empty or repeats an article.'
}
$badCursor = Read-Endpoint "$MobileUrl/v1/contents?platform=wechat&cursor=$($firstIds.x)"
if ($badCursor.items.Count -or $badCursor.next_cursor) { throw 'Accepted a cursor from another platform filter.' }
$unmatched = Read-Endpoint "$MobileUrl/v1/contents?platform=__no_such_platform__"
if ($unmatched.items.Count -or $unmatched.next_cursor) { throw 'A platform filter with no matches returned articles.' }
$null = Read-Endpoint "$MobileUrl/v1/contents/$([Guid]::Empty)" 404

Write-Output 'PASS 021: real combined feed and all four platform filters, cursor pagination, details and read-only routes.'

if ($Images) {
    $sampleSql = @'
SELECT DISTINCT ON (c.platform) c.platform || '|' || c.id::text
FROM data.contents c
JOIN data.content_objects o ON o.content_id=c.id AND o.version=c.version
JOIN data.retention_policies p ON p.source_id=c.source_id AND p.kind=o.kind
WHERE c.status='active' AND o.kind='image' AND o.status='ready' AND o.object_key IS NOT NULL
  AND p.storage_allowed AND (o.expires_at IS NULL OR o.expires_at>now())
  AND c.platform IN ('wechat','douyin','xiaohongshu')
ORDER BY c.platform, coalesce(c.published_at,c.collected_at) DESC,c.id DESC;
'@
    $samples = $sampleSql | docker compose exec -T db psql -XAtq -U postgres -d platform -v ON_ERROR_STOP=1
    if ($LASTEXITCODE) { throw 'Could not find archived images in the local database.' }
    $articles = @{}
    foreach ($sample in $samples) {
        $platform, $contentId = $sample -split '\|', 2
        $articles[$platform] = $contentId
    }
    foreach ($platform in @('wechat', 'douyin', 'xiaohongshu')) {
        if (!$articles.ContainsKey($platform)) { throw "No stored images for $platform." }
        $entryWithImages = Read-Endpoint "$MobileUrl/v1/contents/$($articles[$platform])"
        if (!$entryWithImages.images.Count) { throw "The archived $platform images were missing in article detail." }
        $image = $entryWithImages.images[0]
        if ($image.url -ne "/v1/contents/$($entryWithImages.id)/images/$($image.id)") {
            throw 'Image was not linked to the article through the mobile service.'
        }
        $file = Invoke-WebRequest -Uri ($MobileUrl + $image.url) -TimeoutSec 8
        if ($file.Headers['Content-Type'] -notmatch '^image/' -or $file.RawContentLength -eq 0) {
            throw "The archived $platform image did not return image bytes."
        }
        $null = Read-Endpoint "$LocalFeedUrl$($image.url)" 401
        $null = Read-Endpoint "$MobileUrl/v1/contents/$([Guid]::Empty)/images/$($image.id)" 404
    }
    Write-Output 'PASS 021: WeChat, Douyin and Xiaohongshu archived images return displayable bytes from their own articles.'
}
