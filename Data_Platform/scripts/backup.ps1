#requires -Version 7.4
param([string]$Destination = (Join-Path $env:LOCALAPPDATA 'TangFinancial/Backups'))
$ErrorActionPreference = 'Stop'
$folder = Join-Path ([IO.Path]::GetFullPath($Destination)) ([datetime]::UtcNow.ToString('yyyyMMddTHHmmssZ')+'-'+[guid]::NewGuid().ToString('N').Substring(0,8))
$null = New-Item -ItemType Directory -Path $folder
$info = [Diagnostics.ProcessStartInfo]::new('docker')
$info.UseShellExecute=$false
$info.RedirectStandardInput=$true
$info.RedirectStandardOutput=$true
foreach ($arg in 'compose','run','--rm','-T','--no-deps','-v',"${folder}:/backup",'migrate','python','-m','app.backup','hold') {
    $info.ArgumentList.Add($arg)
}
$process=[Diagnostics.Process]::Start($info)
try {
    $line=$process.StandardOutput.ReadLineAsync()
    if (-not $line.Wait(900000)) { throw 'Snapshot preparation timed out' }
    $snapshot=$line.Result
    if ($snapshot -notmatch '^[A-Fa-f0-9]+-[A-Fa-f0-9]+-\d+$') {throw 'Snapshot provider did not return a valid ID'}
    $dump=Join-Path $folder 'database.dump'
    docker compose exec -T db pg_dump -U postgres -d platform --format=custom "--snapshot=$snapshot" > $dump
    if ($LASTEXITCODE) {throw 'pg_dump failed'}
    $process.StandardInput.WriteLine('dump-complete')
    $process.StandardInput.Close()
    if (-not $process.WaitForExit(60000) -or $process.ExitCode) {throw 'Snapshot holder failed'}
    $hashes=[ordered]@{}
    foreach ($name in 'database.dump','manifest.json') {
        $hashes[$name]=(Get-FileHash -LiteralPath (Join-Path $folder $name) -Algorithm SHA256).Hash
    }
    $hashes | ConvertTo-Json | Set-Content -Encoding utf8 -LiteralPath (Join-Path $folder 'complete.json')
    Write-Output $folder
} finally {
    if (-not $process.HasExited) { $process.StandardInput.Close(); $null=$process.WaitForExit(15000) }
    $process.Dispose()
}
