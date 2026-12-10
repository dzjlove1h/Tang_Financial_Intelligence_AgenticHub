param(
    [string]$MobileUrl = 'http://127.0.0.1:4173',
    [string]$LocalWechatUrl = 'http://127.0.0.1:18762',
    [string]$PlatformUrl = 'http://127.0.0.1:18761',
    [Guid]$OtherPlatformId = [Guid]::Empty
)

$ErrorActionPreference = 'Stop'
if (-not $env:DP_MOBILE_WECHAT_KEY) { throw 'Set DP_MOBILE_WECHAT_KEY for this check.' }

function Read-Endpoint([string]$url, [int]$status = 200, [hashtable]$headers = @{}, [string]$method = 'GET') {
    $reply = Invoke-WebRequest -Uri $url -Method $method -Headers $headers -SkipHttpErrorCheck -TimeoutSec 8
    if ([int]$reply.StatusCode -ne $status) { throw "$method $url expected $status, got $($reply.StatusCode)" }
    return $reply.Content | ConvertFrom-Json
}

$headers = @{Authorization = "Bearer $env:DP_MOBILE_WECHAT_KEY"}
$null = Read-Endpoint "$PlatformUrl/v1/contents?limit=1" 401
$null = Read-Endpoint "$LocalWechatUrl/v1/contents?limit=1" 401
$null = Read-Endpoint "$LocalWechatUrl/v1/contents" 405 $headers 'POST'

$first = Read-Endpoint "$MobileUrl/v1/contents?platform=wechat&limit=20"
if ($first.items.Count -ne 20 -or !$first.next_cursor -or ($first.items.platform -ne 'wechat').Count) {
    throw 'Expected a paginated WeChat-only feed.'
}
$second = Read-Endpoint "$MobileUrl/v1/contents?platform=wechat&limit=20&cursor=$($first.next_cursor)"
if (!$second.items.Count -or @($second.items.id | Where-Object { $_ -in $first.items.id }).Count) {
    throw 'Continuation is empty or duplicates a first-page article.'
}
$unfiltered = Read-Endpoint "$MobileUrl/v1/contents?limit=1"
if ($unfiltered.items[0].id -ne $first.items[0].id) { throw 'Default feed did not use the WeChat upstream.' }
$other = Read-Endpoint "$MobileUrl/v1/contents?platform=x&limit=20"
if ($other.items.Count -or $other.next_cursor) { throw 'Found non-WeChat content.' }

$entry = @($first.items + $second.items | Where-Object { $_.body_preview -and $_.source_url -like 'https://mp.weixin.qq.com/*' })[0]
if (!$entry) { throw 'No readable, archived WeChat article in the first two pages.' }
$detail = Read-Endpoint "$MobileUrl/v1/contents/$($entry.id)"
if ($detail.id -ne $entry.id -or $detail.source_url -ne $entry.source_url -or !$detail.paragraphs.Count) {
    throw 'The stored article detail did not match the list item.'
}
if ($OtherPlatformId -ne [Guid]::Empty) {
    $null = Read-Endpoint "$MobileUrl/v1/contents/$OtherPlatformId" 404
}

Write-Output 'PASS 021: real WeChat list, cursor pagination and detail; localhost credentials, platform scope and read-only routes verified.'
