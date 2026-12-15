#requires -Version 7.4
# Run interactively as the Windows account that owns Docker Desktop.
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Split-Path -Parent $PSScriptRoot)).Path
$name = 'Tang-020-Reader'
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$node = (Get-Command node.exe -CommandType Application | Select-Object -First 1).Source
$docker = (Get-Command docker.exe -CommandType Application | Select-Object -First 1).Source
$shell = (Get-Process -Id $PID).Path
$script = Join-Path $root 'scripts/reader-service.mjs'
& $node $script $docker $shell --check
if ($LASTEXITCODE) {throw 'Reader preflight failed'}
$previous = Get-ScheduledTask -TaskName $name -TaskPath '\' -ErrorAction SilentlyContinue
if ($previous -and ($previous.Actions.Count -ne 1 -or $previous.Actions.WorkingDirectory -ne $root -or
    $previous.Actions.Execute -ne $node -or !$previous.Actions.Arguments.StartsWith('"scripts/reader-service.mjs" '))) {
    throw 'Another task owns this name'
}
$action = New-ScheduledTaskAction -Execute $node -WorkingDirectory $root -Argument ('"scripts/reader-service.mjs" "{0}" "{1}"' -f $docker,$shell)
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 30 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName $name -TaskPath '\' -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description 'Tang 020 local reader gateways. No model or content tasks.' -Force | Out-Null
Start-ScheduledTask -TaskName $name -TaskPath '\'
Get-ScheduledTask -TaskName $name -TaskPath '\' | Select-Object TaskName, State
