# Run only the requested stage, with local tools and synthetic inputs.
param(
    [Parameter(Mandatory)][ValidateSet('C1','C2','C3','C4','C5','C6')][string]$Stage,
    [string]$Image='tang-data-platform-media:dev'
)
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
$test='tests.check_video_'+$Stage.ToLowerInvariant()
$flags=@('run','--rm','--pull','never','--entrypoint','python','-w','/srv',
    '-e','PYTHONDONTWRITEBYTECODE=1','-e','OMP_THREAD_LIMIT=1',
    '-v',"$root/app:/srv/app:ro",'-v',"$root/tests:/srv/tests:ro")
if ($Stage -eq 'C2') {
    $model=(Resolve-Path -LiteralPath "$root/.local/models/paraformer-zh-onnx").Path
    $flags+=@('-v',"${model}:/models/paraformer:ro")
}
docker @flags --network none $Image -m unittest -v $test
if ($LASTEXITCODE) { throw "020 $Stage verification failed" }
