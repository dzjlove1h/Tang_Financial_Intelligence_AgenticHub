# PowerShell 7, Docker. Fixtures only. Never load the live Compose stack.
param(
    [Parameter(Mandatory)][ValidateSet('D1','D2','D3','D4','E1','E3','E4','F1','F2','F3','F4')][string]$Stage,
    [string]$Image='tang-data-platform-media:020c-test',
    [switch]$ExportSchema
)
$ErrorActionPreference='Stop'
if (($Stage -in 'E4','F2','F4') -and -not $PSBoundParameters.ContainsKey('Image')) {
    # The media-only test image predates the membership dependencies of app.main.
    $Image='tang-data-platform-api:flash-015-1214'
}
$root=Split-Path -Parent $PSScriptRoot
$test='tests.check_fusion_'+$Stage.ToLowerInvariant()
$flags=@('run','--rm','--pull','never','--entrypoint','python','-w','/srv',
    '-e','PYTHONDONTWRITEBYTECODE=1','-e','DP_ENV=local','-e','DP_MM_FUSION=simulation',
    '-v',"$root/app:/srv/app:ro",'-v',"$root/tests:/srv/tests:ro")
if ($Stage -in 'D3','D4','E1','E3','E4','F1','F2','F3','F4') {
    $oldFile=$env:COMPOSE_FILE
    $oldProject=$env:COMPOSE_PROJECT_NAME
    $group='dp-fusion-test-'+[guid]::NewGuid().ToString('N')
    $env:COMPOSE_FILE=(Resolve-Path -LiteralPath "$root/tests/compose.fusion.yaml").Path
    $env:COMPOSE_PROJECT_NAME=$group
    $compose=@('compose','-p',$group,'-f',$env:COMPOSE_FILE)
    try {
        docker @compose up -d --pull never --wait db
        if ($LASTEXITCODE) {throw 'temporary database'}
        if ((docker network inspect "${group}_default" --format '{{.Internal}}') -ne 'true') {throw 'network isolation'}
        $flags+=@('--network',"${group}_default",'-v',"$root/database/migrations:/srv/database/migrations:ro",
            '-e','PGHOST=db','-e','PGDATABASE=platform','-e','PGUSER=postgres','-e','DP_FUSION_TEST_ISOLATED=1',
            '-e','APP_DB_PASSWORD=fixture','-e','IDENTITY_DB_PASSWORD=fixture')
        docker @flags $Image -m app.migrate
        if ($LASTEXITCODE) {throw 'migration failed'}
        if ($ExportSchema) {
            if ((docker compose ps -q db) -ne (docker @compose ps -q db)) {throw 'unexpected export target'}
            & "$root/scripts/export-schema.ps1"
            & "$root/scripts/export-schema.ps1" -Check
        }
        $cases=@($test)
        if ($Stage -eq 'F4') {
            $cases=@("$test.Release","$test.Unlink.test_approved_unlink_invalidates_all_read_paths",
                'tests.check_fusion_f2.Search.test_legacy_tools_remain_available_when_off',
                'tests.check_fusion_f3.Bot.test_purposes_and_stale_citation')
        }
        if ($Stage -eq 'F3') {
            $cases+=@('tests.check_fusion_f2.Search.test_chinese_amount_and_provenance',
                'tests.check_fusion_f2.Search.test_recheck_before_return',
                'tests.check_fusion_f2.Search.test_switch_scope_and_audit')
        }
        if ($Stage -eq 'F1') {
            $model=(Resolve-Path -LiteralPath "$root/.local/models/paraformer-zh-onnx").Path
            $flags+=@('-e','DP_VIDEO_TEST_ISOLATED=1','-e','OMP_THREAD_LIMIT=1',
                '-e','OMP_NUM_THREADS=1','-v',"${model}:/models/paraformer:ro")
            $cases=@("$test.Timing.test_short","$test.Timing.test_long","$test.Timing.test_partial")
        }
        if ($Stage -in 'E4','F4') {
            # Mount just the import dependencies of app.main, matching the API Dockerfile.
            foreach ($path in @('scripts/probe_xiaohongshu_http.py','scripts/x_direct.py','scripts/x_public_io.py',
                    'tools/WeixinMp-Python-Collector-Verify-Windows-x64/WeixinMp-Windows-x64/WeixinMpVerify.py')) {
                if (!(Test-Path -LiteralPath "$root/$path" -PathType Leaf)) { throw 'Missing API import dependency' }
                $flags+=@('-v',"$root/${path}:/srv/${path}:ro")
            }
        }
        if ($Stage -eq 'E4') {
            $cases+=@('tests.check_summary_access.SummaryAccess.test_preview_read_only_and_speech_pin',
                'tests.check_fusion_d4.Jobs.test_authenticated_http_preview_and_citation')
        }
        if ($Stage -eq 'E3') {
            $cases=@('tests.check_fusion_d4.Jobs.test_authenticated_http_preview_and_citation',
                'tests.check_fusion_d4.Jobs.test_cancel_only_own_subscription_and_release',
                'tests.check_fusion_d4.Jobs.test_timeout_preserves_preview_blocks_replay',
                'tests.check_fusion_d4.Jobs.test_max_attempts_and_manual_retry')
        }
        if ($Stage -eq 'D4') {
            $flags+=@('-e','DP_VIDEO_TEST_ISOLATED=1')
            $cases+=@('tests.check_fusion_d2.FusionCheck.test_tail_synthesis_and_six_sections',
                'tests.check_fusion_d2.FusionCheck.test_selection_must_reference_supported_ids',
                'tests.check_fusion_d3.Ledger.test_zero_budget_never_sends',
                'tests.check_fusion_d3.Ledger.test_settlement_cached_tokens_and_replay',
                'tests.check_local_evidence.LayoutChecks.test_routes_and_local_only',
                'tests.check_local_evidence.EvidenceChecks.test_no_writes_on_estimate_and_concurrent_reuse',
                'tests.check_video_c6.VideoJobs.test_contract_rejects_external_execution',
                'tests.check_video_c6.VideoJobs.test_http_authenticated_video_target_and_local_budget')
        }
        docker @flags $Image -m unittest -v @cases
        if ($LASTEXITCODE) {throw "020 $Stage verification failed"}
    } finally {
        docker @compose down --timeout 10
        $env:COMPOSE_FILE=$oldFile
        $env:COMPOSE_PROJECT_NAME=$oldProject
    }
    return
}
docker @flags --network none $Image -m unittest -v $test
if ($LASTEXITCODE) { throw "020 $Stage verification failed" }
