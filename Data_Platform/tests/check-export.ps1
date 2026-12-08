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
Write-Output 'PASS local X response format, author matching, atomic reject, replay and normal paged ingestion'
