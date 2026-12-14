#requires -Version 7.4
# Windows local development only. No account is created by a database migration.
param(
    [Parameter(Mandatory)][guid]$Organization,
    [Parameter(Mandatory)][guid]$Owner,
    [Parameter(Mandatory)][ValidatePattern('^[a-z0-9][a-z0-9-]{1,39}$')][string]$Code,
    [ValidateRange(1024,65535)][int]$Port=18761
)
$ErrorActionPreference='Stop'
if (!$IsWindows -or $env:DP_LOCAL_DEV_MEMBER -cne "$Organization/$Owner") { throw 'Use the verified Windows development membership.' }
$root=Split-Path -Parent $PSScriptRoot
$directory=Join-Path $root '.local/012-accounts'
$path=Join-Path $directory '模拟账号.txt'
$origin="http://127.0.0.1:$Port"
$headers=@{Origin=$origin; 'X-Session-Required'='1'}
$adminSession=[Microsoft.PowerShell.Commands.WebRequestSession]::new()

function Invoke-MemberRequest($Method,$Route,$Body=$null,$Expected=200,$Revision=$null,$Guest=$false) {
    $selected=if ($Guest) { @{Origin=$origin} } else { $headers.Clone() }
    if ($Revision) { $selected['If-Match']='"'+$Revision+'"' }
    $options=@{Method=$Method;Uri="$origin/v1/$Route";Headers=$selected;SkipHttpErrorCheck=$true;MaximumRedirection=0;NoProxy=$true}
    if (!$Guest) { $options.WebSession=$adminSession }
    if ($null -ne $Body) {
        $options.ContentType='application/json; charset=utf-8'
        $options.Body=($Body | ConvertTo-Json -Compress)
    }
    $reply=Invoke-WebRequest @options
    if ($reply.StatusCode -ne $Expected) { throw "Unexpected status $($reply.StatusCode) on $Method $Route" }
    if ($Expected -ne 204) { return ($reply.Content | ConvertFrom-Json) }
}

function New-DemoPassword {
    return [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(20)).ToLowerInvariant()
}

Push-Location $root
try {
    $mode=docker compose exec -T api printenv DP_ENV
    if ($LASTEXITCODE -or $mode -ne 'local') {throw 'Only available for local development.'}
    $null=New-Item -ItemType Directory -Force -Path $directory
    $sid=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $null=icacls.exe $directory /inheritance:r /grant:r "*${sid}:(OI)(CI)F"
    if ($LASTEXITCODE) { throw 'Could not restrict the credential directory.' }
    $members=@(
        @('operator','平台管理员','admin','原成员绑定'),
        @('demo.admin','江岚','admin','模拟管理员'),
        @('reader.chen','陈予安','member','模拟研究员'),
        @('reader.lin','林珂','member','模拟编辑'),
        @('former.zhou','周然','member','模拟停用')
    )
    $first=!(Test-Path -LiteralPath $path)
    if ($first) {
        $rows=@("本机模拟账号    http://localhost:4180/    企业代码 $Code","账号`t昵称`t角色`t用途`t初始密码")
        foreach ($entry in $members) { $rows+=($entry -join "`t")+"`t"+(New-DemoPassword) }
        [IO.File]::WriteAllLines($path,[string[]]$rows,[Text.UTF8Encoding]::new($true))
    }
    $file=Get-Content -Encoding utf8 -LiteralPath $path
    if (!$file[0].EndsWith(" $Code")) { throw 'This file belongs to another organization.' }
    $pw=@{}
    foreach ($line in $file[2..6]) {
        $parts=$line.Split("`t")
        $pw[$parts[0]]=$parts[4]
    }
    if (!$pw.operator) {throw 'Missing owner credential.'}
    $state=docker compose exec -T db psql -X -U postgres -d platform -Atc "select status from identity.memberships where org_id='$Organization' and user_id='$Owner' and role='admin'"
    if ($state -eq 'legacy') {
        $pw.operator | docker compose run --rm --no-deps -T migrate python -m app.cutover --org $Organization --user $Owner bind --code $Code --login operator --nickname 平台管理员
        if ($LASTEXITCODE) { throw 'Existing membership binding failed.' }
    } elseif ($state -ne 'active' -or $first) { throw 'Only the initial legacy administrator can be bound.' }
    $who=Invoke-MemberRequest POST auth/login @{org_code=$Code;login='operator';password=$pw.operator;device_label='本机初始化'}
    if ($who.user_id -ne "$Owner" -or $who.org_id -ne "$Organization" -or $who.role -ne 'admin') {throw 'Unexpected administrator.'}
    $headers['X-CSRF-Token']=$who.csrf_token
    foreach ($entry in $members[1..4]) {
        $login,$nickname,$role,$usage=$entry
        $route='admin/members'
        $item=(Invoke-MemberRequest GET "$route`?query=$login").items | Where-Object login -CEQ $login
        if (!$item) {
            $item=Invoke-MemberRequest POST $route @{login=$login;nickname=$nickname;role=$role} 201
        } elseif ($item.nickname -ne $nickname -or $item.role -ne $role) {throw 'Member identity conflict.'}
        $target="$route/$($item.user_id)"
        if ($item.status -eq 'invited') {
            $activation=Invoke-MemberRequest POST "$target/tickets" @{purpose='activate'} 201
            $null=Invoke-MemberRequest POST auth/activate @{ticket=$activation.ticket;new_password=$pw[$login]} 204 $null $true
            $item=(Invoke-MemberRequest GET "$route`?query=$login").items | Where-Object login -CEQ $login
        }
        if ($login -eq 'former.zhou' -and $item.status -eq 'active') {
            $item=Invoke-MemberRequest PATCH $target @{status='disabled';reason='停用验收'} 200 $item.revision
        }
        Write-Output "$usage · $login · $($item.status)"
    }
    Write-Output "Credential file $path"
} finally {
    try { if ($headers['X-CSRF-Token']) { $null=Invoke-MemberRequest POST auth/logout } }
    finally { Pop-Location }
}
