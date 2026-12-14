# 本机信息广场（4173）：复用已运行的 mobile-feed / mobile-listen 本机服务，不启动或重建容器。
# 当 020 实时服务已启动时启用点按生成。Published 模式只读已发布摘要。
param([string]$DeepSeekUrl = '', [ValidateRange(1,65535)][int]$Port = 4173,
      [ValidateSet('Detect','Live','Published')][string]$SummaryMode = 'Detect', [switch]$NoReload, [switch]$ParallelReader, [switch]$OriginalReader)

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
$community = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $community
$keyFile = Join-Path (Split-Path -Parent $community) 'Data_Platform/.local/mobile-feed-dev.key'
if (!(Test-Path -LiteralPath $keyFile)) { throw '缺少本机开发密钥，请先运行一次 start-mobile-preview.ps1' }
$env:DP_MOBILE_FEED_KEY = (Get-Content -LiteralPath $keyFile -Raw).Trim()
$env:MOBILE_HOST = '127.0.0.1'
$env:MOBILE_PORT = [string]$Port
$env:MOBILE_LOCAL_FEED_URL = 'http://127.0.0.1:18762'
$env:MOBILE_LOCAL_LISTEN_URL = 'http://127.0.0.1:18763'
$env:MOBILE_LIVE_RELOAD = if ($NoReload) { '0' } else { '1' }
if ($DeepSeekUrl) { $env:MOBILE_DEEPSEEK_URL = $DeepSeekUrl } else { Remove-Item Env:MOBILE_DEEPSEEK_URL -ErrorAction SilentlyContinue }
& ./scripts/run-reader-server.ps1 -Mode $SummaryMode -ParallelReader:$ParallelReader -OriginalReader:$OriginalReader
