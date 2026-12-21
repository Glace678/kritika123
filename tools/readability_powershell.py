# 【模块职责】用官方 PowerShell 语法树解析受检脚本，不执行脚本。
# 【上游入口与下游输出】接收受检路径和源码，返回每个文件的问题行。
# 【线程模型与不变量】一次批量解析；解析器缺失或结果不全即拒绝报告通过。
# 【安全修改指南】Windows 的 BOM 与行尾规范仍由主入口核验。
import json
import shutil
import subprocess

# ParseInput inspects syntax only. It never dot-sources or executes any project file.
POWERSHELL = r"""
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [Console]::InputEncoding
$files = [Console]::In.ReadToEnd() | ConvertFrom-Json
$modernKinds = 'QuestionQuestion','QuestionQuestionEquals','QuestionDot','QuestionLBracket','AndAnd','OrOr'
$ignored = @('Comment', 'NewLine', 'EndOfInput', 'LineContinuation', 'Semi',
    'LCurly', 'RCurly', 'AtCurly', 'LParen', 'RParen', 'AtParen', 'LBracket', 'RBracket', 'Comma')
$controlTypes = @('IfStatementAst', 'ForStatementAst', 'ForEachStatementAst',
    'WhileStatementAst', 'DoWhileStatementAst', 'DoUntilStatementAst',
    'TryStatementAst', 'CatchClauseAst', 'SwitchStatementAst', 'TrapStatementAst')
function Get-NodeDepth($node, $functionScope) {
    $depth = 0
    $cursor = $node
    while ($cursor -and $cursor -ne $functionScope) {
        $kind = $cursor.GetType().Name
        if ($kind -eq 'FunctionDefinitionAst') {
            break
        }
        if ($controlTypes -contains $kind) {
            $depth += 1
        }
        $cursor = $cursor.Parent
    }
    return $depth
}
function Nearest-Function($node) {
    $cursor = $node.Parent
    while ($cursor) {
        if ($cursor -is [Management.Automation.Language.FunctionDefinitionAst]) {
            return $cursor
        }
        $cursor = $cursor.Parent
    }
    return $null
}
foreach ($file in $files) {
    $tokens = $null
    $err = $null
    $tree = [Management.Automation.Language.Parser]::ParseInput($file.code,[ref]$tokens,[ref]$err)
    $loops = $tree.FindAll({param($node) $node -is [Management.Automation.Language.ForStatementAst]},$true)
    $ternary = $tree.FindAll({param($node) $node.GetType().Name -eq 'TernaryExpressionAst'},$true)
    $modern = @($tokens | Where-Object { $modernKinds -contains $_.Kind.ToString() })
    $syntax = @($err | ForEach-Object {$_.Extent.StartLineNumber})
    $modernErr = @($err | Where-Object {
        $_.Extent.StartScriptPosition.Line -match '\?\?=|\?\?|\?\.|\?\[|&&|\|\|'
    } | ForEach-Object {$_.Extent.StartLineNumber})
    $forbidden = @($modern + @($ternary) | ForEach-Object {$_.Extent.StartLineNumber})
    $forbidden = @($forbidden + $modernErr | Sort-Object -Unique)
    $packed = @()
    for ($i = 0; $i -lt $tokens.Length - 1; $i++) {
        $token = $tokens[$i]
        if ($token.Kind.ToString() -ne 'Semi') { continue }
        if ($tokens[$i+1].Kind.ToString() -in 'Comment','NewLine','RCurly','EndOfInput') { continue }
        $inHeader = $false
        foreach ($loop in $loops) {
            if ($token.Extent.StartOffset -ge $loop.Extent.StartOffset -and
                $token.Extent.EndOffset -le $loop.Body.Extent.StartOffset) {
                $inHeader = $true
            }
        }
        if (-not $inHeader) { $packed += $token.Extent.StartLineNumber }
    }
    $active = [Collections.Generic.HashSet[int]]::new()
    foreach ($token in $tokens) {
        if ($ignored -notcontains $token.Kind.ToString()) {
            [void]$active.Add($token.Extent.StartLineNumber)
        }
    }
    $lines = $file.code -split '\r?\n'
    $wide = @()
    foreach ($row in $active) {
        $text = $lines[$row - 1].Replace("`t", '    ')
        if ($text.Length -gt 115 -and $text -notmatch 'https?://|\b(SELECT|INSERT INTO|DELETE FROM|UPDATE|CREATE TABLE|ALTER TABLE)\b') {
            $wide += $row
        }
    }
    $long = @()
    $deep = @()
    $functions = $tree.FindAll({ param($item) $item -is [Management.Automation.Language.FunctionDefinitionAst] }, $true)
    foreach ($function in $functions) {
        $count = 0
        for ($row = $function.Extent.StartLineNumber; $row -le $function.Extent.EndLineNumber; $row++) {
            if ($active.Contains($row)) {
                $count += 1
            }
        }
        if ($count -gt 50) {
            $long += $function.Extent.StartLineNumber
        }
    }
    foreach ($node in $tree.FindAll({ param($item) $controlTypes -contains $item.GetType().Name }, $true)) {
        $scope = Nearest-Function $node
        if ((Get-NodeDepth $node $scope) -gt 3) {
            if ($scope) {
                $deep += $scope.Extent.StartLineNumber
            } else {
                $deep += $node.Extent.StartLineNumber
            }
        }
    }
    $answer = @{
        path = $file.path
        syntax = $syntax
        packed_lines = @($packed | Sort-Object -Unique)
        powershell_grammar = $forbidden
        long_code_lines = @($wide | Sort-Object -Unique)
        long_functions = @($long | Sort-Object -Unique)
        excess_depth = @($deep | Sort-Object -Unique)
    }
    $answer | ConvertTo-Json -Compress
}
"""


def inspect_powershell(files, results):
    if not files:
        return
    runtime = shutil.which("pwsh") or shutil.which("powershell")
    if not runtime:
        raise RuntimeError("PowerShell is required; refusing a partial pass")
    cmd = [runtime, "-NonInteractive", "-NoProfile", "-Command", POWERSHELL]
    result = subprocess.run(
        cmd, input=json.dumps(files), capture_output=True, encoding="utf-8", check=True
    )
    rows = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
    if len(rows) != len(files):
        raise RuntimeError("incomplete PowerShell parser output")
    for row in rows:
        name = row.pop("path")
        for kind, values in row.items():
            results[name][kind].extend(values)
