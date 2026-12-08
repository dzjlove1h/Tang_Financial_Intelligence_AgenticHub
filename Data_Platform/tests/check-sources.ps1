param([string]$BaseUrl = 'http://127.0.0.1:18761')
$ErrorActionPreference = 'Stop'
$org = 'acceptance-' + [guid]::NewGuid()
function New-Member($name,$role) {
    $token = docker compose run --rm --no-deps -T migrate python -m app.identity --org $org --name $name --role $role
    if ($LASTEXITCODE) { throw 'Provisioning failed' }
    return @{Authorization = "Bearer $token"}
}
function Request($method,$path,$headers,$body=$null,$status=200) {
    $argsMap = @{Method=$method; Uri="$BaseUrl/v1/$path"; Headers=$headers; SkipHttpErrorCheck=$true}
    if ($null -ne $body) { $argsMap.Body = $body | ConvertTo-Json; $argsMap.ContentType = 'application/json; charset=utf-8' }
    $response = Invoke-WebRequest @argsMap
    if ($response.StatusCode -ne $status) { throw "$method $path expected $status got $($response.StatusCode)" }
    return $response.Content | ConvertFrom-Json
}
$admin = New-Member 'Admin' 'admin'
$member = New-Member 'Member' 'member'
$source = @{platform='x'; handle=$org; display_name='Local test'; scope='personal'}
$private = (Request POST sources $member $source).id
if (@(Request GET sources $admin).Count -ne 0) { throw 'Private source leaked' }
$null = Request POST "sources/$private/actions/pause" $admin $null 404
$source.scope = 'organization'
$null = Request POST sources $member $source 403
$promotion = (Request POST "sources/$private/promotions" $member).id
$public = (Request POST "promotions/$promotion/approved" $admin).public_source_id
if ((Request POST sources $admin $source).id -ne $public) { throw 'Duplicate public source' }
$null = Request POST "sources/$public/actions/subscribe" $member
$null = Request POST "sources/$public/actions/unsubscribe" $member
$adminPublic = @(Request GET sources $admin)[0]
$memberPrivate = @(Request GET sources $member) | Where-Object id -EQ $private
if (-not $adminPublic.subscribed -or $adminPublic.account_id -ne $memberPrivate.account_id) { throw 'Subscription or identity reuse failed' }
foreach ($action in 'pause','resume','archive','request-delete') {
    $null = Request POST "sources/$public/actions/$action" $admin
}
$adminPublic = @(Request GET sources $admin)[0]
if ($adminPublic.business_status -ne 'archived' -or $adminPublic.enabled) { throw 'Archive or unverified scheduling failed' }
$null = Request GET sources @{} $null 401
Write-Output "PASS scope, approval, identity reuse, subscription isolation, pause/resume/archive and deletion request ($org)"
