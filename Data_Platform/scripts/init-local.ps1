$ErrorActionPreference = 'Stop'
$target = Join-Path (Split-Path -Parent $PSScriptRoot) '.env'
if (Test-Path -LiteralPath $target) {
    Write-Output 'Local environment already exists.'
    return
}
function New-LocalSecret {
    $bytes = [byte[]]::new(32)
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    return [Convert]::ToBase64String($bytes)
}
$settings = "DB_ADMIN_PASSWORD=$(New-LocalSecret)`nAPP_DB_PASSWORD=$(New-LocalSecret)`n"
$stream = [System.IO.File]::Open($target, [System.IO.FileMode]::CreateNew)
try {
    $data = [Text.Encoding]::UTF8.GetBytes($settings)
    $stream.Write($data, 0, $data.Length)
} finally { $stream.Dispose() }
Write-Output 'Created .env with random local credentials.'
