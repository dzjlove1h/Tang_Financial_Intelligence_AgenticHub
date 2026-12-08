param([string]$BaseUrl='http://127.0.0.1:18761')
$ErrorActionPreference='Stop'
$org='acceptance-'+[guid]::NewGuid()
. (Join-Path $PSScriptRoot 'local-api.ps1')
$actor=New-Member 'Private reader' 'member'
$other=New-Member 'Other reader' 'member'
$sid=(Request POST sources $actor @{platform='x';scope='personal';display_name='Anchor fixture'}).id
function Stage-Version($text) {
    $doc=@{source_ref=$sid;platform='x';body_text=$text;external_content_id='anchor-fixture';retention_basis='自有验收文本'}
    $null=Request POST "sources/$sid/inputs" $actor @{document=$doc;operation_id=[guid]::NewGuid()}
    $null=Request POST "sources/$sid/sync" $actor @{operation_id=[guid]::NewGuid()}
}
Stage-Version '甲📊增长乙'
$id=(Request GET contents $actor).items[0].id
$path="contents/$id/anchors/resolve"
$anchor=@{original_version=1;paragraph_id='p1';start=2;selected_text='增长';prefix='📊';suffix='乙'}
if ((Request POST $path $actor $anchor).start -ne 2) {throw 'Original code-point anchor mismatch'}
Stage-Version "新增段落`n甲📊增长乙"
$moved=Request POST $path $actor $anchor
if ($moved.status -ne 'resolved' -or $moved.paragraph_id -ne 'p2') {throw 'Reanchoring failed'}
Stage-Version "甲📊增长乙`n甲📊增长乙"
if ((Request POST $path $actor $anchor).status -ne 'ambiguous') {throw 'Ambiguous selection incorrectly resolved'}
Stage-Version '观点已移除'
if ((Request POST $path $actor $anchor).status -ne 'missing') {throw 'Missing selection incorrectly resolved'}
$null=Request POST $path $other $anchor 404
$first=Request GET "sources/$sid/events?limit=2" $actor
$next=Request GET "sources/$sid/events?after=$($first.cursor)&limit=2" $actor
if (($first.items.version -join ',') -ne '1,2' -or ($next.items.version -join ',') -ne '3,4') {throw 'Event replay lost ordering'}
$empty=Request GET "sources/$sid/events?after=$($next.cursor)" $actor
if ($empty.items.Count -ne 0 -or $empty.cursor -ne $next.cursor) {throw 'End-of-stream cursor changed'}
$null=Request GET "sources/$sid/events" $other $null 404
Write-Output "PASS versioned reading, Unicode offsets, anchor recovery, 4 cursor-paged events and access isolation"
