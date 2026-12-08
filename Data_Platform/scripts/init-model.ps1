$ErrorActionPreference = 'Stop'
$directory = Join-Path (Split-Path -Parent $PSScriptRoot) '.local/models'
$null = New-Item -Type Directory -Force -Path $directory
$name = 'qwen2.5-0.5b-instruct-q4_k_m.gguf'
$digest = '74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db'
$revision = '9217f5db79a29953eb74d5343926648285ec7e67'
$target = Join-Path $directory $name
if ((Test-Path $target) -and (Get-FileHash $target).Hash -eq $digest) {
    Write-Output 'Validated local model.'
    return
}
$part = Join-Path $directory ($name + '.part')
$ProgressPreference = "SilentlyContinue"
$size=491400032
$block=8MB
$url="https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/$revision/$name"
$indices=0..([int][math]::Ceiling($size/$block)-1)
$indices | ForEach-Object -ThrottleLimit 4 -Parallel {
    $ErrorActionPreference='Stop'
    $ProgressPreference='SilentlyContinue'
    $start=[long]$_*$using:block
    $end=[math]::Min($using:size-1,$start+$using:block-1)
    $chunk="$using:part.$_"
    if ((Test-Path $chunk) -and (Get-Item $chunk).Length -eq $end-$start+1) { return }
    $r=Invoke-WebRequest -Uri ("${using:url}?chunk="+$_) -Headers @{Range="bytes=$start-$end"} -TimeoutSec 120 -MaximumRetryCount 2
    if ($r.StatusCode -ne 206 -or $r.RawContentLength -ne $end-$start+1) {throw "Range verification failed for $_"}
    [IO.File]::WriteAllBytes($chunk,$r.Content)
}
$out=[IO.File]::Create($part)
try {
    foreach ($index in $indices) {
        $stream=[IO.File]::OpenRead("$part.$index")
        try {$stream.CopyTo($out)} finally {$stream.Dispose()}
    }
} finally {$out.Dispose()}
if ((Get-FileHash $part).Hash -ne $digest) {throw 'Model SHA-256 verification failed'}
Move-Item -LiteralPath $part -Destination $target -Force
foreach ($index in $indices) {Remove-Item -LiteralPath "$part.$index"}
Write-Output 'Verified Qwen2.5-0.5B-Instruct Q4_K_M.'
