$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$name = 'vosk-model-small-cn-0.22'
$root = Join-Path (Split-Path -Parent $PSScriptRoot) '.local/models'
$null = New-Item -ItemType Directory -Force -Path $root
$archive = Join-Path $root "$name.verified.zip"
$expected = '3af8b0e7e0f835ae9d414ce5df580237a3cfb08d586c9fbbb0f7ff29ad5b14ba'
if (!(Test-Path $archive) -or (Get-FileHash $archive).Hash -ne $expected) {
    $part = "$archive.part"
    $urls = @("https://huggingface.co/localstack/vosk-models/resolve/main/$name.zip","https://alphacephei.com/vosk/models/$name.zip")
    foreach ($url in $urls) {
        try {
            Invoke-WebRequest $url -OutFile $part -TimeoutSec 120
            if ((Get-FileHash $part).Hash -ne $expected) { throw 'Model SHA-256 mismatch' }
            Move-Item -LiteralPath $part -Destination $archive -Force
            break
        } catch { Write-Warning "Model download failed at $(([uri]$url).Host)" }
    }
}
if (!(Test-Path $archive) -or (Get-FileHash $archive).Hash -ne $expected) { throw 'No verified model available' }
Expand-Archive -LiteralPath $archive -DestinationPath $root -Force
Write-Output "Verified and extracted $name"
