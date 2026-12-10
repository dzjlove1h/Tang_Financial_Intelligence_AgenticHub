param(
    [string]$MobileUrl = 'http://127.0.0.1:4173',
    [string]$LocalFeedUrl = 'http://127.0.0.1:18762',
    [string]$PlatformUrl = 'http://127.0.0.1:18761'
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
