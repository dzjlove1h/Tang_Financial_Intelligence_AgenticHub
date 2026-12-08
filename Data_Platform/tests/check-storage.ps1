param([string]$BaseUrl='http://127.0.0.1:18761')
$ErrorActionPreference='Stop'
$org='acceptance-'+[guid]::NewGuid()
. (Join-Path $PSScriptRoot 'local-api.ps1')
$actor=New-Member 'Storage test' 'member'
$sid=(Request POST sources $actor @{platform='wechat';scope='personal';display_name='Storage fixture'}).id
$doc=@{source_ref=$sid;platform='wechat';body_text='uniquewordforretention';retention_basis='自有测试内容'}
$inputBody=@{document=$doc;operation_id=[guid]::NewGuid()}
$null=Request POST "sources/$sid/inputs" $actor $inputBody
$null=Request POST "sources/$sid/sync" $actor @{operation_id=[guid]::NewGuid()}
$article=(Request GET 'contents?query=uniquewordforretention' $actor).items[0]
$asset=@{content_id=$article.id;version=1;kind='raw';source_url='https://example.org/sample';data='c2FtcGxl';media_type='text/plain'}
$ref=Request POST "sources/$sid/objects" $actor $asset
if ($ref.status -ne 'reference') {throw 'Restricted asset was stored'}
$policy=@{storage_allowed=$true;export_allowed=$true;retention_days=7;basis='自有测试内容'}
$null=Request PUT "sources/$sid/retention/raw" $actor $policy
$stored=Request POST "sources/$sid/objects" $actor $asset
function Read-Sample($id) {
    $response=Invoke-WebRequest -Uri "$BaseUrl/v1/sources/$sid/objects/$id" -Headers $actor
    $value=[Text.Encoding]::UTF8.GetString($response.Content)
    if ($value -ne 'sample') {throw 'Object bytes mismatch'}
}
Read-Sample $stored.id
# This is a project-local acceptance operation. The named data volume is retained.
docker compose up -d --force-recreate objects
if ($LASTEXITCODE) {throw 'Could not recreate object container'}
$ready=$false
for ($attempt=0; $attempt -lt 20; $attempt++) {
    try {Read-Sample $stored.id; $ready=$true; break} catch {Start-Sleep -Seconds 1}
}
if (-not $ready) {throw 'Persistent object unavailable after container recreation'}
$second=Request POST "sources/$sid/objects" $actor $asset
$null=Request DELETE "sources/$sid/objects/$($second.id)" $actor
$null=Request GET "sources/$sid/objects/$($second.id)" $actor $null 404
$policy.storage_allowed=$false
$policy.export_allowed=$false
$null=Request PUT "sources/$sid/retention/body" $actor $policy
if ((Request GET "contents/$($article.id)" $actor).body_text) {throw 'Revoked body remains visible'}
if ((Request GET 'contents?query=uniquewordforretention' $actor).items.Count) {throw 'Revoked body searchable'}
$inputBody.operation_id=[guid]::NewGuid()
$null=Request POST "sources/$sid/inputs" $actor $inputBody 403
Write-Output "PASS object retention, volume recreation, export, deletion, body revocation and search. Fixture=$($stored.id)"
