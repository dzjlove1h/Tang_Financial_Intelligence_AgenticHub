#requires -Version 7.4
param([switch]$Check, [switch]$Knowledge, [switch]$Community)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$target = Join-Path $root 'database/表字段索引.md'
$query = @'
SELECT json_agg(t ORDER BY schema_name,table_name) FROM (
    SELECT n.nspname AS schema_name, c.relname AS table_name,
           (SELECT json_agg(json_build_object(
               'name', a.attname, 'type', format_type(a.atttypid,a.atttypmod),
               'required', a.attnotnull, 'default_value', pg_get_expr(d.adbin,d.adrelid),
               'stored', a.attgenerated = 's'
           ) ORDER BY a.attnum)
              FROM pg_attribute a LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
             WHERE a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped) AS columns,
           (SELECT json_agg(pg_get_constraintdef(k.oid,true) ORDER BY k.conname)
              FROM pg_constraint k WHERE k.conrelid=c.oid) AS constraints,
           (SELECT json_agg(pg_get_indexdef(i.indexrelid) ORDER BY ci.relname)
              FROM pg_index i JOIN pg_class ci ON ci.oid=i.indexrelid
             WHERE i.indrelid=c.oid AND NOT EXISTS (
                 SELECT 1 FROM pg_constraint k WHERE k.conindid=i.indexrelid)
           ) AS indexes
    FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
    WHERE c.relkind='r' AND n.nspname IN ('data','dp_meta','identity','audit')
) t;
'@
if ($Community -and $Knowledge) { throw 'Choose one schema' }
if ($Community) {
    $target = Join-Path $root 'database/knowledge/社区表字段索引.md'
    $query = $query.Replace("('data','dp_meta','identity','audit')", "('community')")
}
if ($Knowledge) {
    $target = Join-Path $root 'database/knowledge/表字段索引.md'
    $query = $query.Replace("('data','dp_meta','identity','audit')", "('knowledge')")
}
Push-Location $root
try {
    $raw = $query | docker compose exec -T db psql -XAtq -v ON_ERROR_STOP=1 -U postgres -d platform
    if ($LASTEXITCODE) {throw 'Could not read PostgreSQL schema'}
    $tables = ($raw -join [Environment]::NewLine) | ConvertFrom-Json
    $lines = [Collections.Generic.List[string]]::new()
    $lines.Add('# 已落地的表与字段')
    $lines.Add('')
    $lines.Add("当前共 $($tables.Count) 张表。维护入口为 scripts/export-schema.ps1，结构变更请追加 SQL 迁移。")
    foreach ($t in $tables) {
        $lines.Add('')
        $lines.Add("## $($t.schema_name).$($t.table_name)")
        $lines.Add('')
        $lines.Add('| 字段 | PostgreSQL 类型 | 必填 | 默认值 |')
        $lines.Add('| --- | --- | --- | --- |')
        foreach ($col in $t.columns) {
            $required = if ($col.required) {'是'} else {'否'}
            $default = if ($null -eq $col.default_value) {'—'} else {
                # pg_get_expr formats CASE across lines. Keep each Markdown row intact.
                $expr = $col.default_value.Trim().Replace('|','\|') -replace '\r?\n[ \t]*',' '
                if ($col.stored) { "GENERATED ALWAYS AS ($expr) STORED" } else { $expr }
            }
            $lines.Add("| $($col.name) | $($col.type) | $required | $default |")
        }
        foreach ($entry in @($t.constraints) + @($t.indexes)) {
            if ($entry) {
                $lines.Add('')
                $lines.Add(('- `{0}`' -f $entry))
            }
        }
    }
    $doc = ($lines -join "`n") + "`n"
    if ($Check) {
        if (!(Test-Path $target) -or [IO.File]::ReadAllText($target).Replace("`r`n","`n") -cne $doc) {
            throw 'Field dictionary differs from the installed schema'
        }
    } else { [IO.File]::WriteAllText($target,$doc) }
    Write-Output "PASS schema dictionary ($($tables.Count) tables)"
} finally { Pop-Location }
