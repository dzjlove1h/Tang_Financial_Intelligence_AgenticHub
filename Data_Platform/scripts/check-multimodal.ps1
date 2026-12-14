#requires -Version 7.4
# 026. Temporary platform and model fixtures. Reader tests also exercise local read-only
# flash-news and operations endpoints. No model downloads or paid inference.
[CmdletBinding()]
param([ValidateSet('All','Backend','Integration','Measurements')][string]$Suite='All')
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
$names='COMPOSE_PROJECT_NAME','COMPOSE_FILE','COMPOSE_DISABLE_ENV_FILE','MOBILE_PLAYWRIGHT','MOBILE_TEST_SESSION_FILE','MOBILE_TEST_API'
$previous=@{}
foreach ($name in $names) { $previous[$name]=[Environment]::GetEnvironmentVariable($name) }
$OutputEncoding=[Text.UTF8Encoding]::new($false)

function Invoke-ReaderSuite {
    $env:MOBILE_TEST_API=$base
    $org='join-026-'+[guid]::NewGuid()
    . ./tests/local-api.ps1
    $BaseUrl=$base
    $alice=New-Member 'Fixture A' 'member'
    $bob=New-Member 'Fixture B' 'member'
    function Add-ReadingSample($headers,$platform,$count,$title){
        $sid=(Request POST sources $headers @{platform=$platform;scope='personal';display_name=$title}).id
        foreach($i in 1..$count){
            $doc=@{platform=$platform;source_ref=$sid;title="$title$i";body_text="自有验收正文第一段。`n自有验收正文第二段。";source_url="https://example.invalid/$([guid]::NewGuid())";retention_basis="合成验收素材"}
            $null=Request POST "sources/$sid/inputs" $headers @{operation_id=[guid]::NewGuid();document=$doc}
        }
        $null=Request POST "sources/$sid/sync" $headers @{operation_id=[guid]::NewGuid()}
    }
    Add-ReadingSample $alice 'x' 22 '移动验收资料甲'
    Add-ReadingSample $alice 'wechat' 1 '移动验收公众号'
    Add-ReadingSample $bob 'x' 1 '移动验收资料乙'
    $env:MOBILE_TEST_SESSION_FILE=[IO.Path]::GetTempFileName()
    Push-Location -LiteralPath '../Knowledge&Community'
    try {
        [IO.File]::WriteAllText($env:MOBILE_TEST_SESSION_FILE,(@{owner=$alice.Authorization.Substring(7);other=$bob.Authorization.Substring(7)} | ConvertTo-Json -Compress))
        $paths=@(Get-ChildItem -LiteralPath 'tests/mobile','tests/pc' -Filter '*.test.mjs' -File | ForEach-Object {$_.FullName})
        if (!$paths.Count) {throw 'No reader tests'}
        node --test --test-reporter=spec --test-concurrency=1 @paths
        if ($LASTEXITCODE){throw 'reader test failure'}
    }finally{
        Remove-Item -LiteralPath $env:MOBILE_TEST_SESSION_FILE
        Pop-Location
    }
}

function Invoke-BackendSuite {
    # G1–G8 use a codec-enabled API image. Supply only the prior redacted comparison counters.
    $manualCases = 1..8 | ForEach-Object { "tests.check_g$_" }
    $metrics = (Resolve-Path -LiteralPath 'docs/026-多模态模型对照计量.json').Path
    docker compose run --rm --pull never -T --no-deps `
        -v "${metrics}:/srv/docs/026-多模态模型对照计量.json:ro" manual `
        python -m unittest -v @manualCases tests.check_model_comparison
    if ($LASTEXITCODE) {throw 'Manual analysis regression failed'}
    $apiCases=@(
        'check_ai_gateway','check_deepseek','check_deepseek_summary','check_summary_access','check_reading',
        'check_speech_interrupt','check_speech_stream','check_qwen_tts_retry',
        'check_fusion_e4','check_fusion_f2','check_fusion_f4.Release',
        'check_fusion_f4.Unlink.test_approved_unlink_invalidates_all_read_paths'
    ) | ForEach-Object { "tests.$_" }
    docker compose run --rm --pull never -T --no-deps migrate python -m unittest -v @apiCases
    if ($LASTEXITCODE) {throw 'API regression failed'}
    docker compose run --rm --pull never -T --no-deps migrate python -m tests.check_enrichment
    if ($LASTEXITCODE) {throw 'Legacy summary regression failed'}
    $mediaCases=@(
        'check_summary_video','check_local_evidence','check_video_c1','check_video_c2','check_video_c3',
        'check_video_c4','check_video_c5','check_video_c6',
        'check_fusion_d1','check_fusion_d2','check_fusion_d3','check_fusion_d4','check_fusion_e1','check_fusion_f3',
        'check_fusion_f1.Timing.test_short','check_fusion_f1.Timing.test_long','check_fusion_f1.Timing.test_partial'
    ) | ForEach-Object { "tests.$_" }
    docker compose run --rm --no-deps -T --pull never -e PGUSER=postgres -e DP_VIDEO_TEST_ISOLATED=1 `
        -e PYTHONPATH=/srv:/srv/tests media python -m unittest -v @mediaCases
    if ($LASTEXITCODE) {throw 'Media regression failed'}
}

function Invoke-Measurements {
    docker compose run --rm --no-deps -T --pull never media python -m tests.measure_multimodal
    if ($LASTEXITCODE) {throw 'Quality measurement failed'}
    docker compose run --rm --no-deps -T --pull never -e PGUSER=postgres -e DP_MEASURE_026=1 media python -m unittest -v `
        tests.check_fusion_d4.Jobs.test_authenticated_http_preview_and_citation
    if ($LASTEXITCODE) {throw 'Latency measurement failed'}
}

function Invoke-IntegrationSuite {
    $env:MOBILE_PLAYWRIGHT=(Resolve-Path -LiteralPath .local/tts-acceptance-tools/node_modules/playwright).Path
    docker compose up -d --no-deps --pull never speech-worker
    if ($LASTEXITCODE) {throw 'Speech fixture failed'}
    $base='http://'+(docker compose port loopback 8000)
    if($base -notmatch '^http://127\.0\.0\.1:[1-9][0-9]+$'){throw "Bad test port $base"}
    Write-Output $base
    Invoke-RestMethod "$base/health" -TimeoutSec 8
    & ./tests/check-listen-media.ps1 -BaseUrl $base -Browser
    foreach ($case in 'article-detail','anchors','tools','speech','qwen-speech','listen-narration') {
        & "./tests/check-$case.ps1" -BaseUrl $base
    }
    Invoke-ReaderSuite
    docker compose up -d --no-deps --pull never media
    if ($LASTEXITCODE) {throw 'Media fixture failed'}
    & ./tests/check-media.ps1 -BaseUrl $base
}

Push-Location -LiteralPath $root
try {
    $env:COMPOSE_FILE=(Resolve-Path -LiteralPath 'tests/compose.acceptance.yaml').Path
    $env:COMPOSE_DISABLE_ENV_FILE='true'
    foreach ($stage in 'Backend','Integration','Measurements') {
        if ($Suite -ne 'All' -and $Suite -ne $stage) {continue}
        $group='dp-accept-026-'+[guid]::NewGuid().ToString('N')
        $env:COMPOSE_PROJECT_NAME=$group
        try {
            $services=@('api')
            if ($stage -eq 'Integration') {$services+='loopback'}
            docker compose up -d --pull never --wait @services
            if ($LASTEXITCODE) {throw 'Temporary API failed'}
            if ((docker network inspect "${group}_default" --format '{{.Internal}}') -ne 'true') {throw 'Network isolation failed'}
            switch ($stage) {
                'Backend' {Invoke-BackendSuite}
                'Integration' {Invoke-IntegrationSuite}
                'Measurements' {Invoke-Measurements}
            }
            if ($stage -eq 'Measurements') {
                Write-Output 'MEASURED 026. Review QUALITY and P95_MS before any release decision.'
            } else {
                Write-Output "PASS 026 $stage"
            }
        } finally {
            docker compose -p $group -f "$root/tests/compose.acceptance.yaml" down --timeout 10
            if ($LASTEXITCODE) {throw "Check temporary project $group"}
        }
    }
} finally {
    foreach ($name in $names) {[Environment]::SetEnvironmentVariable($name,$previous[$name])}
    Pop-Location
}
