#requires -Version 7.4
param(
    [int[]]$Feature,
    [string[]]$Case,
    [switch]$Browser,
    [switch]$Preview
)
$ErrorActionPreference = 'Stop'
$casesByFeature = @{
    '003'='schema'; '008'='article-detail'; '010'='foundation'; '011'=@('budget','export','billing')
    '012'=@('sources','identity'); '013'='management'; '014'='ingestion'; '015'='schedule'
    '016'=@('recovery','collectors'); '017'='ingestion'; '018'='storage'; '020'=@('summary','media','summary-deepseek','ai-gateway')
    '021'='anchors'; '022'=@('speech','qwen-speech','listen-narration','listen-media'); '023'='references'; '025'='tools'
}
if (!$Feature) { throw 'Select the changed milestone with -Feature, e.g. -Feature 020 -Case media.' }
$ids = @($Feature | ForEach-Object { '{0:D3}' -f $_ })
foreach ($id in $ids) {
    if (!$casesByFeature.ContainsKey($id)) { throw "No automated functional case for milestone $id." }
}
$selected = @($ids | ForEach-Object { $casesByFeature[$_] } | Select-Object -Unique)
if ($Case) {
    foreach ($name in $Case) {
        if ($name -notin $selected) { throw "Case $name does not belong to the selected milestones." }
    }
    $selected = @($selected | Where-Object { $_ -in $Case })
}
if ($Browser -and !($selected | Where-Object { $_ -in 'speech','qwen-speech','listen-media','management' })) {
    throw 'Browser verification applies to management and speech.'
}
Write-Output ("Selected {0}: {1}" -f ($ids -join ','),($selected -join ', '))
if ($Preview) { return }

$root = Split-Path -Parent $PSScriptRoot
$project = 'tang-acceptance-'+[guid]::NewGuid().ToString('N')
$names = 'COMPOSE_PROJECT_NAME','DP_PORT','TEST_BASE_URL','DP_ENV'
$old = @{}
foreach ($name in $names) { $old[$name] = [Environment]::GetEnvironmentVariable($name) }
Push-Location $root
try {
    $socket = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,0)
    $socket.Start()
    try { $env:DP_PORT = [string]$socket.LocalEndpoint.Port } finally { $socket.Stop() }
    $env:COMPOSE_PROJECT_NAME = $project
    $env:DP_ENV = 'local'
    $env:TEST_BASE_URL = "http://127.0.0.1:$env:DP_PORT"
    $services = @('api')
    if ($selected | Where-Object { $_ -in 'schedule','recovery','references','storage' }) { $services += 'scheduler' }
    if ($selected | Where-Object { $_ -in 'article-detail','storage','speech','qwen-speech','listen-narration','listen-media','media','summary-deepseek' }) { $services += 'objects' }
    if ($selected | Where-Object { $_ -in 'qwen-speech','listen-narration','listen-media' }) { $services += 'speech-worker' }
    if ('media' -in $selected) { $services += 'media' }
    docker compose up -d --wait --build @services
    if ($LASTEXITCODE) { throw 'Selected services failed to start' }
    foreach ($name in $selected) {
        switch ($name) {
            'identity' {
                docker compose run --no-deps --rm -T -e PYTHONPATH=/srv -e IDENTITY_TEST_PROJECT=$project -v "${root}/tests:/srv/tests:ro" migrate python tests/check_identity.py
                if ($LASTEXITCODE) { throw 'Identity acceptance failed' }
            }
            'schema' { & ./scripts/export-schema.ps1 -Check }
            'foundation' { & ./scripts/check-foundation.ps1 -Port ([int]$env:DP_PORT) }
            'management' {
                node tests/check-management.cjs
                if ($LASTEXITCODE) { throw 'Management browser check failed' }
            }
            'budget' {
                Get-Content -Raw -Encoding utf8 tests/check_providers.py | docker compose exec -T api python -
                if ($LASTEXITCODE) { throw 'Budget check failed' }
            }
            'collectors' {
                uv run --no-project --python 3.12 python -m tests.check_collectors
                if ($LASTEXITCODE) { throw 'Collector API check failed' }
            }
            { $_ -in 'recovery','summary' } {
                $test = if ($name -eq 'summary') { 'check_enrichment.py' } else { 'check_recovery.py' }
                Get-Content -Raw -Encoding utf8 "tests/$test" | docker compose run --rm --no-deps -T migrate python -
                if ($LASTEXITCODE) { throw "Failed $name check" }
            }
            'ai-gateway' {
                docker compose run --rm --no-deps -T -e DP_AI_TEST_ISOLATED=1 -e SUMMARY_TEST_LIVE=0 -v "$root/tests:/srv/tests:ro" -v "$root/ai-providers.env.example:/srv/ai-providers.env.example:ro" migrate python -m unittest -v tests.check_ai_gateway tests.check_deepseek
                if ($LASTEXITCODE) { throw 'AI gateway check failed' }
            }
            'summary-deepseek' {
                docker compose run --rm --no-deps -T -e PYTHONPATH=/srv -v "$root/tests:/srv/tests:ro" migrate python /srv/tests/check_deepseek_summary.py
                if ($LASTEXITCODE) { throw 'DeepSeek summary check failed' }
            }
            'speech' { & ./tests/check-speech.ps1 -BaseUrl $env:TEST_BASE_URL -Browser:$Browser }
            'qwen-speech' { & ./tests/check-qwen-speech.ps1 -BaseUrl $env:TEST_BASE_URL -Browser:$Browser }
            'listen-media' { & ./tests/check-listen-media.ps1 -BaseUrl $env:TEST_BASE_URL -Browser:$Browser }
            default { & "./tests/check-$name.ps1" -BaseUrl $env:TEST_BASE_URL }
        }
    }
    Write-Output ("PASS selected cases: "+($selected -join ', '))
} finally {
    docker compose -p $project --profile ai --profile media down -v
    foreach ($name in $names) { [Environment]::SetEnvironmentVariable($name, $old[$name]) }
    Pop-Location
}
