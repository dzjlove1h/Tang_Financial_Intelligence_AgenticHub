param([string]$BaseUrl='http://127.0.0.1:18761')
$ErrorActionPreference='Stop'
$org='acceptance-'+[guid]::NewGuid()
. (Join-Path $PSScriptRoot 'local-api.ps1')
$actor=New-Member 'Researcher' 'member'
$other=New-Member 'Other researcher' 'member'
$sid=(Request POST sources $actor @{platform='x';scope='personal';display_name='自有研究资料'}).id
$doc=@{platform='x';source_ref=$sid;body_text='现金流测试样本';source_url='https://example.org/research';retention_basis='自有研究资料'}
$null=Request POST "sources/$sid/inputs" $actor @{operation_id=[guid]::NewGuid();document=$doc}
$null=Request POST "sources/$sid/sync" $actor @{operation_id=[guid]::NewGuid()}
$query=@{query='现金流'}
$matches=Request POST 'tools/search_contents' $actor $query
if ($matches.items.Count -ne 1 -or (Request POST 'tools/search_contents' $other $query).items.Count -ne 0) {throw 'Search visibility mismatch'}
$id=$matches.items[0].id
$req=@{content_id=$id;version=1}
$article=Request POST 'tools/get_content' $actor $req
$citation=$article.citations[0]
if ($citation.paragraph_id -ne 'p1' -or $citation.source_url -ne $doc.source_url -or $citation.content_id -ne $id -or $citation.version -ne 1) {throw 'Cannot trace paragraph'}
$denial=Request POST 'tools/get_content' $other $req 404
if (!$denial.request_id -or $denial.code -ne 'not_found') {throw 'Missing denial correlation ID'}
$null=Request POST 'tools/generate_content_summary' $actor $req 404
$null=Request PUT "sources/$sid/retention/summary" $actor @{storage_allowed=$true;retention_days=1;basis='本地测试'}
# The synthetic text needs distinct body storage and explicit summary authorization.
$null=Request POST 'tools/generate_content_summary' $actor $req 404
$null=Request PUT "sources/$sid/retention/body" $actor @{storage_allowed=$true;basis='合成测试正文'}
$null=Request PUT "sources/$sid/retention/summary" $actor @{storage_allowed=$true;deepseek_summary_allowed=$true;retention_days=1;basis='仅用于临时库的合成测试任务'}
$job=Request POST 'tools/generate_content_summary' $actor $req
if (!$job.id -or $job.input_content_version -ne 1) {throw 'Missing versioned summary task'}
$null=Request POST 'tools/generate_content_summary' $other $req 404
if (!(Request GET 'tools/index-health' $actor).ready) {throw 'Search index unavailable'}
$count=docker compose exec -T db psql -U postgres -d platform -Atc "select count(*) from data.agent_tool_calls where content_id='$id' and status=404"
if ([int]$count -ne 4) {throw 'Missing denied tool call audit records'}
$match=docker compose exec -T db psql -U postgres -d platform -Atc "select status from data.agent_tool_calls where id='$($denial.request_id)'"
if ($match -ne '404') {throw 'Denied HTTP request could not be traced'}
Write-Output 'PASS two-identity agent tools, paragraph citation, gated summary, correlated error audit and index readiness'
