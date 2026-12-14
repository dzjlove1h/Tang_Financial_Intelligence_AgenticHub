#requires -Version 7.4
[CmdletBinding()]
param(
    [string]$Python,
    [ValidateRange(1,65535)][int]$Port = 18761,
    [string]$Settings = '.local/api-host.env',
    [string]$CaFile
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root
try {
    if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
        throw "Local API port $Port already in use"
    }
    # Use resolved settings only. No API container, relay, migration or background job is started.
    $json = docker compose -f compose.yaml -f compose.host.yaml --profile container-api config --format json
    if ($LASTEXITCODE) { throw 'Cannot load local platform settings' }
    $services = ($json | ConvertFrom-Json -AsHashtable).services
    $vars = @{}
    foreach ($item in $services.api.environment.GetEnumerator()) {
        if ($item.Key -match '^(DP_|PG|OBJECT_|IDENTITY_DB_PASSWORD$|DEEPSEEK_API_KEY$|GLM_API_KEY$)') {
            $vars[$item.Key] = $item.Value
        }
    }
    $vars.DP_ENV = 'local'
    if (Test-Path -LiteralPath $Settings) {
        foreach ($line in (Get-Content -LiteralPath $Settings -Encoding utf8)) {
            if ($line -match '^\s*(#|$)') { continue }
            if ($line -cmatch '^LOCAL_API_PYTHON=(.+)$') {
                if (!$Python) { $Python = $Matches[1] }
                continue
            }
            if ($line -cmatch '^LOCAL_API_CA_FILE=(.+)$') {
                if (!$CaFile) { $CaFile = $Matches[1] }
                continue
            }
            if ($line -cnotmatch '^(DP_[A-Z0-9_]+)=(.*)$') { throw 'Invalid local API setting' }
            $vars[$Matches[1]] = $Matches[2]
        }
    }
    if (!$Python) { $Python = '.local/native-api/venv/Scripts/python.exe' }
    $pythonPath = (Resolve-Path -LiteralPath $Python).Path
    if ($vars.DP_ENV -ne 'local') { throw 'This script is for the local API only' }
    foreach ($service in 'db','objects') {
        $ports = @($services[$service].ports)
        if ($ports.Count -ne 1 -or $ports[0].host_ip -ne '127.0.0.1' -or !$ports[0].published) {
            throw "Expected a loopback-only binding for $service"
        }
    }
    $vars.PGHOST = '127.0.0.1'
    $vars.PGPORT = $services.db.ports[0].published
    $vars.OBJECT_ENDPOINT = "http://127.0.0.1:$($services.objects.ports[0].published)"
    $vars.DP_TTS_BASE_URL = $vars.DP_TTS_BASE_URL.Replace('host.docker.internal','127.0.0.1')
    $vars.PYTHONUTF8 = '1'
    $vars.NO_PROXY = "localhost,127.0.0.1,::1,$env:NO_PROXY"
    if ($CaFile) { $vars.SSL_CERT_FILE = (Resolve-Path -LiteralPath $CaFile).Path }
    $logDir = New-Item -Path '.local/native-api' -ItemType Directory -Force
    $prefix = Join-Path $logDir.FullName "api-$Port-$(Get-Date -Format yyyyMMdd-HHmmss)"
    $launch = @('-u','-m','uvicorn','app.local_api:app','--host','127.0.0.1','--port',"$Port",
                '--no-access-log','--no-proxy-headers','--lifespan','on')
    $process = Start-Process -FilePath $pythonPath -WorkingDirectory $root -WindowStyle Hidden -ArgumentList $launch -Environment $vars -RedirectStandardOutput "$prefix.stdout.log" -RedirectStandardError "$prefix.stderr.log" -PassThru
    $url = "http://127.0.0.1:$Port/health"
    for ($i=0; $i -lt 30; $i++) {
        if ($process.HasExited) { break }
        try {
            $response = Invoke-RestMethod -Uri $url -NoProxy -TimeoutSec 3
            if ($response.status -eq 'ready' -and !$process.HasExited) {
                $process.Id | Set-Content -LiteralPath (Join-Path $logDir.FullName "api-$Port.pid")
                Write-Output "Native API ready $url (process $($process.Id))"
                return
            }
        } catch [System.Net.Http.HttpRequestException], [Microsoft.PowerShell.Commands.HttpResponseException], [System.Threading.Tasks.TaskCanceledException] {}
        Start-Sleep -Milliseconds 500
    }
    throw "API startup check failed. Inspect $prefix.stderr.log and process $($process.Id)"
} finally {
    Pop-Location
}
