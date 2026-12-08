param([string]$BaseUrl='http://127.0.0.1:18761')
$ErrorActionPreference='Stop'
$org='acceptance-'+[guid]::NewGuid()
. (Join-Path $PSScriptRoot 'local-api.ps1')
$actor=New-Member 'Export owner' 'member'
$other=New-Member 'Other reader' 'member'
$sid=(Request POST sources $actor @{platform='x';scope='personal';display_name='Export fixture';handle='local_fixture'}).id
$path="sources/$sid/imports/x-timeline"
$page=@{data=@(@{id='101';author_id='98';text='自有离线样例'},@{id='102';author_id='99';text='另一个样例'});includes=@{users=@(@{id='98';username='local_fixture'},@{id='99';username='different'})}}
$request=@{operation_id=[guid]::NewGuid();retention_basis='自有离线样例';page=$page}
$null=Request POST $path $actor $request 422
if ((Request GET contents $actor).items.Count) {throw 'Partial import after rejected page'}
$page.data[1].author_id='98'
if ((Request POST $path $actor $request).staged -ne 2) {throw 'Page was partially stored'}
if ((Request POST $path $actor $request).replayed -ne 2) {throw 'Duplicate import'}
$null=Request POST $path $other $request 404
$run=Request POST "sources/$sid/sync" $actor @{operation_id=[guid]::NewGuid();page_size=1}
if ($run.detail_count -ne 2 -or (Request GET contents $actor).items.Count -ne 2) {throw 'Discovery from file failed'}
$cap=Request GET "sources/$sid/import-capabilities" $actor
if (!$cap.enabled -or $cap.mode -ne 'local_file' -or $cap.formats -notcontains 'x-timeline' -or $cap.formats -notcontains 'normalized') {
    throw 'Missing X file capability'
}
$null=Request GET "sources/$sid/import-capabilities" $other $null 404
$documents=@(foreach($post in $page.data) {
    @{platform='x';source_ref=$sid;external_content_id=$post.id;source_url="https://x.com/local_fixture/status/$($post.id)";body_text=$post.text;retention_basis=$request.retention_basis}
})
$normalized=@{operation_id=$request.operation_id;documents=$documents}
$normalPath="sources/$sid/imports/normalized"
if ((Request POST $normalPath $actor $normalized).replayed -ne 2) {throw 'Format switch changed replay identity'}
$normalized.documents[0].body_text='更正后的内容'
$null=Request POST $normalPath $actor $normalized 409
$normalized.operation_id=[guid]::NewGuid()
$normalized.documents=@($documents[0])
if ((Request POST $normalPath $actor $normalized).staged -ne 1) {throw 'Revision not staged'}
$null=Request POST "sources/$sid/sync" $actor @{operation_id=[guid]::NewGuid()}
$articles=(Request GET contents $actor).items
if ($articles.Count -ne 2 -or ($articles|Where-Object version -eq 2).Count -ne 1) {throw 'Format switch duplicated or lost content'}
$wechat=(Request POST sources $actor @{platform='wechat';scope='personal';display_name='本地微信样例'}).id
$wcPath="sources/$wechat/imports/normalized"
$wcCap=Request GET "sources/$wechat/import-capabilities" $actor
if (($wcCap.formats -join ',') -ne 'normalized') {throw 'Invalid platform formats'}
$null=Request POST $wcPath $actor $normalized 422
$normalized.documents[0].source_ref=$wechat
$normalized.documents[0].platform='wechat'
$normalized.documents[0].Remove('source_url')
if ((Request POST $wcPath $actor $normalized).staged -ne 1) {throw 'Normalized WeChat page failed'}
$null=Request POST $wcPath $other $normalized 404
Write-Output 'PASS account matching, source-scoped capabilities, atomic reject, cross-format replay, revisions and normalized WeChat input'
