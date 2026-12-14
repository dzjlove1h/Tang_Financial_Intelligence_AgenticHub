param([string]$BaseUrl='http://127.0.0.1:18761')
$ErrorActionPreference='Stop'
$org='acceptance-'+[guid]::NewGuid()
. (Join-Path $PSScriptRoot 'local-api.ps1')
$actor=New-Member 'Media test' 'member'
$sid=(Request POST sources $actor @{platform='douyin';scope='personal';display_name='自有媒体'}).id
$d=@{platform='douyin';source_ref=$sid;body_text='用本机生成图像和视频测试。';retention_basis='自有材料'}
$null=Request POST "sources/$sid/inputs" $actor @{operation_id=[guid]::NewGuid();document=$d}
$null=Request POST "sources/$sid/sync" $actor @{operation_id=[guid]::NewGuid()}
$article=(Request GET contents $actor).items[0].id
$policy=@{storage_allowed=$true;retention_days=7;basis='自有合成验收素材'}
foreach ($kind in 'image','video','transcript') {$null=Request PUT "sources/$sid/retention/$kind" $actor $policy}
function Recognize($kind,$type,$bytes) {
    $asset=Request POST "sources/$sid/objects" $actor @{content_id=$article;version=1;kind=$kind;media_type=$type;data=[Convert]::ToBase64String($bytes)}
    $path="sources/$sid/objects/$($asset.id)/transcript"
    if ($kind -eq 'image') {
        $denied=Request POST $path $actor $null 409
        if ($denied.detail -ne 'local_ocr_removed') {throw 'Unexpected image transcript response'}
        $null=Request GET $path $actor $null 404
        return
    }
    $null=Request POST $path $actor
    $until=[datetime]::UtcNow.AddSeconds(120)
    do {
        Start-Sleep -Milliseconds 500
        $row=Request GET $path $actor
    } until ($row.processing_status -in 'succeeded','failed','revoked' -or [datetime]::UtcNow -ge $until)
    if ($row.processing_status -ne 'succeeded' -or $row.input_content_version -ne 1) {throw "Recognition failed: $($row.error_message)"}
    $script:lastTranscript = $path
    return $row.transcript
}
Add-Type -AssemblyName System.Drawing
$bmp=[Drawing.Bitmap]::new(800,150)
$g=[Drawing.Graphics]::FromImage($bmp)
$font=[Drawing.Font]::new('Arial',48)
$stream=[IO.MemoryStream]::new()
try {
    $g.Clear([Drawing.Color]::White)
    $g.DrawString('MARKET REPORT',$font,[Drawing.Brushes]::Black,20,16)
    $bmp.Save($stream,[Drawing.Imaging.ImageFormat]::Png)
    Recognize 'image' 'image/png' $stream.ToArray()
} finally {$font.Dispose();$g.Dispose();$bmp.Dispose();$stream.Dispose()}
Add-Type -AssemblyName System.Speech
$base=Join-Path $env:TEMP $org
$voice=[System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
    $zh=$voice.GetInstalledVoices() | Where-Object {$_.VoiceInfo.Culture.Name -eq 'zh-CN'} | Select-Object -First 1
    $voice.SelectVoice($zh.VoiceInfo.Name)
    $voice.SetOutputToWaveFile("$base.wav")
    $voice.Speak('今天是星期一。今天上海的天气很好。')
} finally {$voice.Dispose()}
try {
    docker compose exec -T media mkdir "/tmp/$org"
    if ($LASTEXITCODE) {throw 'Could not allocate fixture directory'}
    docker compose cp "$base.wav" "media:/tmp/$org/sample.wav"
    if ($LASTEXITCODE) {throw 'Could not transfer local speech sample'}
    docker compose exec -T media ffmpeg -v error -f lavfi -i 'color=black:size=128x96:rate=1' -i "/tmp/$org/sample.wav" -shortest -c:v mpeg4 -c:a aac -movflags +faststart "/tmp/$org/sample.mp4"
    if ($LASTEXITCODE) {throw 'Local test video generation failed'}
    docker compose cp "media:/tmp/$org/sample.mp4" "$base.mp4"
    if ($LASTEXITCODE) {throw 'Could not read local video sample'}
    $asr=Recognize 'video' 'video/mp4' ([IO.File]::ReadAllBytes("$base.mp4"))
    if (($asr -replace '\s','') -notmatch '今天|星期|上海|天气') {throw "Unexpected ASR result: $asr"}
    $denied = New-Member 'Second reader' 'member'
    $null = Request GET $script:lastTranscript $denied $null 404
    $policy.storage_allowed = $false
    $null = Request PUT "sources/$sid/retention/transcript" $actor $policy
    $null = Request GET $script:lastTranscript $actor $null 404
    Write-Output "PASS no image OCR, video ASR with scope and withdrawal: $asr"
} finally {
    docker compose exec -T media rm -f "/tmp/$org/sample.wav" "/tmp/$org/sample.mp4"
    docker compose exec -T media rmdir "/tmp/$org"
    foreach ($path in "$base.wav","$base.mp4") {if (Test-Path -LiteralPath $path) {Remove-Item -LiteralPath $path}}
}
