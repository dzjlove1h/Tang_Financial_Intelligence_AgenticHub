# 本机信息广场（4173）：复用已运行的 mobile-feed / mobile-listen 本机服务，不启动或重建容器。
# 与 start-mobile-preview.ps1 的区别：不依赖 PowerShell 7，也不执行 docker compose。
# -DeepSeekUrl：AI 摘要调用的中台地址，默认同 DATA_PLATFORM_URL（http://127.0.0.1:18761）。
param([string]$DeepSeekUrl = '')

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
$community = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $community
$keyFile = Join-Path (Split-Path -Parent $community) 'Data_Platform/.local/mobile-feed-dev.key'
if (!(Test-Path -LiteralPath $keyFile)) { throw '缺少本机开发密钥，请先运行一次 start-mobile-preview.ps1' }
$env:DP_MOBILE_FEED_KEY = (Get-Content -LiteralPath $keyFile -Raw).Trim()
$env:MOBILE_HOST = '127.0.0.1'
Remove-Item Env:MOBILE_PORT -ErrorAction SilentlyContinue
$env:MOBILE_LOCAL_FEED_URL = 'http://127.0.0.1:18762'
$env:MOBILE_LOCAL_LISTEN_URL = 'http://127.0.0.1:18763'
$env:MOBILE_LIVE_RELOAD = '1'
if ($DeepSeekUrl) { $env:MOBILE_DEEPSEEK_URL = $DeepSeekUrl } else { Remove-Item Env:MOBILE_DEEPSEEK_URL -ErrorAction SilentlyContinue }
node scripts/serve-mobile.mjs
