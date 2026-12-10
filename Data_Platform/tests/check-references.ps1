param([string]$BaseUrl='http://127.0.0.1:18761')
$ErrorActionPreference='Stop'
$org='acceptance-'+[guid]::NewGuid()
. (Join-Path $PSScriptRoot 'local-api.ps1')
$actor=New-Member 'Author' 'member'
$reader=New-Member 'Colleague' 'member'
$sid=(Request POST sources $actor @{platform='x';scope='personal';display_name='引用验收'}).id
function Add-Version($text) {
    $doc=@{platform='x';source_ref=$sid;title='测试标题';source_url='https://example.org/self-owned';external_content_id='quote';body_text=$text;retention_basis='自有文本'}
    $null=Request POST "sources/$sid/inputs" $actor @{operation_id=[guid]::NewGuid();document=$doc}
    $null=Request POST "sources/$sid/sync" $actor @{operation_id=[guid]::NewGuid()}
}
Add-Version '只公开增长二字'
$id=(Request GET contents $actor).items[0].id
$feed=(Request GET contents $actor).items[0]
if ($feed.can_reference -or $feed.reference_source_id) {throw 'Unauthorized reference advertised'}
$readerFeed=Request GET contents $reader
if ($readerFeed.items.Count -ne 0) {throw 'Private feed leaked'}
$path="sources/$sid/contents/$id/references"
$req=@{operation_id=[guid]::NewGuid();version=1;reference_type='highlight';paragraph_id='p1';start=3;end=5}
$null=Request POST $path $actor $req 403
$policy=@{allow_article=$true;max_excerpt=2;basis='员工主动分享自有摘录'}
$null=Request PUT "sources/$sid/quote-permission" $actor $policy
$feed=(Request GET contents $actor).items[0]
if (!$feed.can_reference -or $feed.reference_source_id -ne $sid) {throw 'Feed reference source does not match authorized source'}
$article=Request POST $path $actor @{operation_id=[guid]::NewGuid();version=1;reference_type='article'}
if (-not $article.reference_id) {throw 'Advertised article reference could not be prepared'}
$null=Request PUT "sources/$sid/quote-permission" $actor @{allow_article=$false;max_excerpt=2;basis='仅允许摘录'}
$feed=(Request GET contents $actor).items[0]
if ($feed.can_reference -or $feed.reference_source_id) {throw 'Article reference remained enabled'}
$null=Request PUT "sources/$sid/quote-permission" $actor $policy
$ref=Request POST $path $actor $req
if ($ref.snapshot.quoted_text -ne '增长' -or $ref.snapshot.body_text -or $ref.snapshot.note) {throw 'Excerpt scope mismatch'}
$null=Request POST $path $reader $req 404
$admin=New-Member 'Pool administrator' 'admin'
$shared=(Request POST sources $admin @{platform='x';scope='organization';display_name='公共引用来源'}).id
$sql="INSERT INTO data.source_contents(source_id,content_id) VALUES('$shared','$id')"
$sql | docker compose exec -T db psql -Xq -v ON_ERROR_STOP=1 -U postgres -d platform
if ($LASTEXITCODE) {throw 'Could not create shared-source fixture'}
$null=Request PUT "sources/$shared/quote-permission" $admin $policy
$sharedFeed=(Request GET contents $reader).items[0]
if (!$sharedFeed.can_reference -or $sharedFeed.reference_source_id -ne $shared) {throw 'Visible reference source was not selected'}
$sharedRef=Request POST "sources/$shared/contents/$id/references" $reader @{operation_id=[guid]::NewGuid();version=1;reference_type='article'}
if (-not $sharedRef.reference_id) {throw 'Visible source reference could not be prepared'}
$req.end=6
$null=Request POST $path $actor $req 403
$req.end=5
Add-Version '新的文本'
$again=Request POST $path $actor $req
if ($again.reference_id -ne $ref.reference_id -or $again.snapshot.quoted_text -ne '增长') {throw 'Snapshot was lost'}
$probe="references/$($ref.reference_id)/status"
$state=Request GET $probe $reader
if (!$state.available -or $state.snapshot) {throw 'Availability check leaked or missing'}
$null=Request DELETE "references/$($ref.reference_id)" $reader $null 404
$null=Request DELETE "references/$($ref.reference_id)" $actor
if ((Request GET $probe $reader).available) {throw 'Revoked reference remained available'}
$req.operation_id=[guid]::NewGuid()
$retained=Request POST $path $actor $req
$null=Request PUT "sources/$sid/retention/body" $actor @{storage_allowed=$false;basis='撤销正文'}
$feed=(Request GET contents $actor).items[0]
if ($feed.body_preview -or $feed.summary_preview) {throw 'Revoked text preview leaked'}
if ((Request GET "references/$($retained.reference_id)/status" $reader).available) {throw 'Expired quote remained available'}
$deadline=[datetime]::UtcNow.AddSeconds(35)
do {
    $redacted=docker compose exec -T db psql -U postgres -d platform -Atc "select revoked_at is not null and snapshot='{}'::jsonb from data.reference_grants where id='$($retained.reference_id)'"
    if ($redacted -ne 't') {Start-Sleep -Seconds 1}
} until ($redacted -eq 't' -or [datetime]::UtcNow -ge $deadline)
if ($redacted -ne 't') {throw 'Expired snapshot was not erased'}
$org='acceptance-'+[guid]::NewGuid()
$outsider=New-Member 'Other organization' 'admin'
$null=Request GET $probe $outsider $null 404
Write-Output 'PASS explicit quote grant, limited excerpt, stable version snapshot, scoped status and revocation'
