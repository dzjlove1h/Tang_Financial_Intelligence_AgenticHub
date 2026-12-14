# PowerShell 7, Docker. Fixtures only. Never load the live Compose stack.
param(
    [Parameter(Mandatory)][ValidateSet('D1','D2','D3','D4')][string]$Stage,
    [string]$Image='tang-data-platform-media:020c-test'
)
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
$test='tests.check_fusion_'+$Stage.ToLowerInvariant()
$flags=@('run','--rm','--pull','never','--entrypoint','python','-w','/srv',
    '-e','PYTHONDONTWRITEBYTECODE=1','-e','DP_ENV=local','-e','DP_MM_FUSION=simulation',
    '-v',"$root/app:/srv/app:ro",'-v',"$root/tests:/srv/tests:ro")
docker @flags --network none $Image -m unittest -v $test
if ($LASTEXITCODE) { throw "020 $Stage verification failed" }
