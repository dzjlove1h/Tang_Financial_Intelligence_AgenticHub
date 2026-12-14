# Loopback operator console or signed-in reader. Never pass provider keys to Node.
[CmdletBinding()]
param(
    [ValidateSet('mobile','members')][string]$Server='mobile',
    [ValidateSet('Detect','Live','Published')][string]$Mode='Detect',
    [switch]$ParallelReader,
    [switch]$OriginalReader,
    [switch]$CheckOnly
)
$ErrorActionPreference='Stop'
$prior=@{}
foreach ($key in 'DP_LIVE_READER_URL','DP_LIVE_READER_KEY','READER_SUMMARY','MOBILE_TTS_URL') {
    $prior[$key]=[Environment]::GetEnvironmentVariable($key,'Process')
}
Push-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
try {
    $env:READER_SUMMARY='published'
    $env:DP_LIVE_READER_KEY=$null
    if ($ParallelReader -and $OriginalReader) {throw 'Select one reader instance'}
    $readerPort=if($OriginalReader){'18771'}elseif($ParallelReader){'18770'}else{'18769'}
    $readerName=if($OriginalReader){'tang-020-live-reader-3'}elseif($ParallelReader){'tang-020-live-reader-2'}else{'tang-020-live-reader-1'}
    $url="http://127.0.0.1:$readerPort"
    $health=$null
    if ($Mode -ne 'Published') {
        try {
            $health=Invoke-RestMethod "$url/health" -TimeoutSec 3 -MaximumRedirection 0
        } catch {
            if ($Mode -eq 'Live') {throw 'Start the local 020 reader before connecting'}
        }
    }
    if ($Mode -eq 'Live' -or ($health -and $health.manual)) {
        if ($health.status -ne 'ready' -or !$health.manual -or $health.persistent -ne $false) {
            throw 'Unknown reader configuration'
        }
        $container=(docker inspect $readerName | ConvertFrom-Json)[0]
        $binding=@($container.NetworkSettings.Ports.'8000/tcp')
        if (!$container.State.Running -or !$container.HostConfig.ReadonlyRootfs -or
            $binding.Count -ne 1 -or $binding[0].HostIp -ne '127.0.0.1' -or $binding[0].HostPort -ne $readerPort -or
            'DP_LIVE_SUMMARY=manual' -notin $container.Config.Env) {throw 'Check reader binding and mode'}
        $entry=@($container.Config.Env | Where-Object { $_ -cmatch '^DP_LIVE_READER_KEY=[A-Fa-f0-9]{64}$' })
        if ($entry.Count -ne 1) {throw 'Missing server credential'}
        $env:DP_LIVE_READER_KEY=($entry[0] -split '=',2)[1]
        $env:DP_LIVE_READER_URL=$url
        $env:MOBILE_TTS_URL='http://127.0.0.1:8008'
        $env:READER_SUMMARY='live'
        $entry=$null
        $container=$null
    }
    if ($CheckOnly) {
        Write-Output "Reader mode $env:READER_SUMMARY"
        return
    }
    node "scripts/serve-$Server.mjs"
    if ($LASTEXITCODE) {throw 'Reader gateway exited'}
} finally {
    foreach ($key in $prior.Keys) {
        [Environment]::SetEnvironmentVariable($key,$prior[$key],'Process')
    }
    Pop-Location
}
