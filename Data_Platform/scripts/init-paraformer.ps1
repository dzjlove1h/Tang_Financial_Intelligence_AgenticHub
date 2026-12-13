#requires -Version 7.4
$ErrorActionPreference = 'Stop'
$modelDirectory = Join-Path (Split-Path -Parent $PSScriptRoot) '.local/models/paraformer-zh-onnx'
[IO.Directory]::CreateDirectory($modelDirectory) | Out-Null
$model = 'iic/speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-onnx'
$revision = 'v2.0.4'
$artifacts = [ordered]@{
    'am.mvn' = '29b3c740a2c0cfc6b308126d31d7f265fa2be74f3bb095cd2f143ea970896ae5'
    'config.yaml' = 'bfd424b9f61846aac63591e96fe24d66b35f4643bddcb4b9bb759db8f987ab79'
    'model_quant.onnx' = 'b1356989fed8c52c09065e69f48512e9e6d057d5c10c1b36fced21251f4b85d7'
    'tokens.json' = '2b20c2b12572d682afff84ce1c8d560f67b8b32a4c1f21567411d141ed352127'
}
foreach ($artifact in $artifacts.GetEnumerator()) {
    $target = Join-Path $modelDirectory $artifact.Key
    if ((Test-Path -LiteralPath $target) -and (Get-FileHash -LiteralPath $target).Hash -eq $artifact.Value) { continue }
    $temporary = "$target.download"
    $url = "https://modelscope.cn/api/v1/models/$model/repo?Revision=$revision&FilePath=$($artifact.Key)"
    Invoke-WebRequest -Uri $url -OutFile $temporary -TimeoutSec 600
    if ((Get-FileHash -LiteralPath $temporary).Hash -ne $artifact.Value) {
        Remove-Item -LiteralPath $temporary
        throw "Paraformer checksum mismatch for $($artifact.Key)"
    }
    Move-Item -LiteralPath $temporary -Destination $target -Force
}
Write-Output "Ready: Paraformer $revision in $modelDirectory"
