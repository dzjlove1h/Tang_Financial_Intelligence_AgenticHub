#requires -Version 7.4
# Run from Data_Platform. No service starts. Keep database credentials out of arguments.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$forward = @($args)
$module = 'scripts.repair_wechat_articles'
if ($forward.Count -and $forward[0] -eq '--audit') {
    $module = 'scripts.audit_wechat_articles'
    $forward = @($forward | Select-Object -Skip 1)
}
if (!$forward.Count) { $forward = @('--help') }

Push-Location -LiteralPath $root
$previous = @{}
try {
    $python = '.local/native-api/venv/Scripts/python.exe'
    $vars = @{PYTHONUTF8 = '1'; NO_PROXY = "localhost,127.0.0.1,::1,$env:NO_PROXY"}
    if (Test-Path -LiteralPath '.local/api-host.env') {
        foreach ($line in (Get-Content -LiteralPath '.local/api-host.env' -Encoding utf8)) {
            if ($line -cmatch '^LOCAL_API_PYTHON=(.+)$') { $python = $Matches[1] }
            if ($line -cmatch '^LOCAL_API_CA_FILE=(.+)$') {
                $vars.SSL_CERT_FILE = (Resolve-Path -LiteralPath $Matches[1]).Path
            }
        }
    }
    $python = (Resolve-Path -LiteralPath $python).Path
    if ($forward -notcontains '--help' -and $forward -notcontains '-h') {
        $config = docker compose -f compose.yaml -f compose.host.yaml --profile container-api config --format json
        if ($LASTEXITCODE) { throw 'Cannot resolve local platform settings' }
        $services = ($config | ConvertFrom-Json -AsHashtable).services
        foreach ($service in 'db','objects') {
            $ports = @($services[$service].ports)
            if ($ports.Count -ne 1 -or $ports[0].host_ip -ne '127.0.0.1' -or !$ports[0].published) {
                throw "Expected a loopback-only binding for $service"
            }
        }
        foreach ($item in $services.api.environment.GetEnumerator()) {
            if ($item.Key -match '^(PG|OBJECT_)') { $vars[$item.Key] = $item.Value }
        }
        $vars.DP_ENV = 'local'
        $vars.PGHOST = '127.0.0.1'
        $vars.PGPORT = $services.db.ports[0].published
        $vars.OBJECT_ENDPOINT = "http://127.0.0.1:$($services.objects.ports[0].published)"
        $vars.PGOPTIONS = '-c lock_timeout=5000 -c statement_timeout=60000'
        if ($module -eq 'scripts.repair_wechat_articles' -and $forward -ccontains '--apply') {
            $vars.PGOPTIONS += ' -c dp.reading_repair=on'
        } else {
            $vars.PGOPTIONS += ' -c default_transaction_read_only=on'
        }
    }
    foreach ($pair in $vars.GetEnumerator()) {
        $previous[$pair.Key] = [Environment]::GetEnvironmentVariable($pair.Key, 'Process')
        [Environment]::SetEnvironmentVariable($pair.Key, $pair.Value, 'Process')
    }
    & $python -X utf8 -u -m $module @forward
    $code = $LASTEXITCODE
} finally {
    foreach ($pair in $previous.GetEnumerator()) {
        [Environment]::SetEnvironmentVariable($pair.Key, $pair.Value, 'Process')
    }
    Pop-Location
}
exit $code
