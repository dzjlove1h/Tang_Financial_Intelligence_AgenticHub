$ErrorActionPreference = 'Stop'
$target = Join-Path (Split-Path -Parent $PSScriptRoot) '.env'
function New-LocalSecret {
    $bytes = [byte[]]::new(32)
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    return [BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
}
$stream = [IO.File]::Open($target,[IO.FileMode]::OpenOrCreate,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None)
try {
    $existing = [byte[]]::new($stream.Length)
    $null = $stream.Read($existing,0,$existing.Length)
    $settings = [Text.Encoding]::UTF8.GetString($existing)
    $additions = foreach ($name in 'DB_ADMIN_PASSWORD','APP_DB_PASSWORD','IDENTITY_DB_PASSWORD','OBJECT_SECRET','KNOWLEDGE_DB_PASSWORD') {
        if ($settings -notmatch "(?m)^$name=") { "$name=$(New-LocalSecret)" }
    }
    if ($additions) {
        $separator = if ($settings -and -not $settings.EndsWith("`n")) { "`n" } else { '' }
        $data = [Text.Encoding]::UTF8.GetBytes($separator + ($additions -join "`n") + "`n")
        $stream.Write($data,0,$data.Length)
    }
} finally { $stream.Dispose() }
Write-Output 'Local environment is ready.'
