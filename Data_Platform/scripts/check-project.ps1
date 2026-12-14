param([string]$Ruff = 'ruff', [string[]]$PythonFile)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root
try {
    if (!$PythonFile) {
        $tracked = @(git -c core.quotepath=false diff --relative --name-only HEAD -- app tests)
        if ($LASTEXITCODE) { throw 'Unable to determine modified files' }
        $new = @(git -c core.quotepath=false ls-files --others --exclude-standard -- app tests)
        if ($LASTEXITCODE) { throw 'Unable to determine new files' }
        $PythonFile = @(($tracked + $new) | Where-Object { $_ -like '*.py' -and (Test-Path -LiteralPath $_ -PathType Leaf) } | Sort-Object -Unique)
    }
    if ($PythonFile) {
        & $Ruff check -- @PythonFile
        if ($LASTEXITCODE) { throw 'Python lint failed' }
        & $Ruff format --check -- @PythonFile
        if ($LASTEXITCODE) { throw 'Python formatting failed' }
    }
    $plan = Get-Content -Encoding utf8 -Raw 'docs/01-数据中台0.1实施计划与进度.md'
    $readme = Get-Content -Encoding utf8 -Raw 'README.md'
    $rows = [regex]::Matches($plan,'(?m)^\| (\d{3}) \| \*\*[^\r\n]+')
    if (($rows | ForEach-Object { $_.Groups[1].Value }) -join ',' -ne ((1..27 | ForEach-Object { '{0:D3}' -f $_ }) -join ',')) {
        throw 'Expected one consecutively numbered row for each milestone'
    }
    $done = @($rows | Where-Object { $_.Groups[1].Value -ne '027' -and $_.Value.Contains('| 已完成 |') }).Count
    $percent = [math]::Round(100 * $done / 26, 1).ToString('0.#',[cultureinfo]::InvariantCulture)
    foreach ($doc in $plan,$readme) {
        if (!$doc.Contains("**$done / 26 项**。进度 $percent%")) { throw 'Progress totals disagree with accepted rows' }
    }
    $dictionary = Get-Content -Encoding utf8 -Raw 'database/README.md'
    $migrations = @(Get-ChildItem 'database/migrations/*.sql' | Sort-Object Name)
    for ($i=0; $i -lt $migrations.Count; $i++) {
        $name = $migrations[$i].Name
        if (!$name.StartsWith(('{0:D3}_' -f ($i+1))) -or !$dictionary.Contains($name)) {throw "Missing or unindexed migration: $name"}
    }
    $knowledge = @(Get-ChildItem 'database/knowledge/migrations/*.sql' | Sort-Object Name)
    $catalog = Get-Content -Encoding utf8 -Raw 'database/knowledge/README.md'
    if (!$knowledge.Count) { throw 'Missing knowledge migrations' }
    for ($i=0; $i -lt $knowledge.Count; $i++) {
        $name = $knowledge[$i].Name
        if (!$name.StartsWith(('{0:D3}_' -f ($i+1))) -or !$catalog.Contains($name)) { throw "Missing or unindexed knowledge migration: $name" }
    }
    Write-Output "PASS $done/26 ($percent%), $($migrations.Count) platform and $($knowledge.Count) knowledge migrations, $(@($PythonFile | Where-Object { $_ }).Count) Python files checked"
} finally { Pop-Location }
