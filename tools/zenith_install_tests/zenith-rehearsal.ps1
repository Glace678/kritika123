# 【模块职责】在脚本旁的独立演练区切换一份已核准的自有工具目录；不写游戏原件。
# 【上游入口与下游输出】安装与回滚入口提交演练编号及带外清单摘要；只切换同一卷的一个子目录。
# 【线程模型与不变量】独占演练锁；双向校验字节、清单与完整路径集合；有占用或冲突就失败。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅限自有空白测试树，不接收外部路径、不执行包内代码。

[CmdletBinding()]
param(
    [string]$Rehearsal,
    [string]$ManifestSha256,
    [ValidateSet('Install', 'Rollback')][string]$Operation,
    [switch]$Idempotent,
    [switch]$SimulatePostMoveFailure
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Assert-Real([IO.FileSystemInfo]$Entry) {
    if ($Entry.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'The rehearsal tree must not use links.'
    }
    if ($Entry.Name -cnotmatch '^[A-Za-z0-9][A-Za-z0-9._-]{0,93}$' -or $Entry.Name.EndsWith('.')) {
        throw 'Unsupported rehearsal name.'
    }
    if ($Entry.Name -match '^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:[.]|$)') {
        throw 'Reserved component.'
    }
}

function Existing-Node([string]$Parent, [string]$Leaf, [bool]$Directory) {
    $entry = Get-Item -LiteralPath (Join-Path $Parent $Leaf) -Force
    Assert-Real $entry
    if ($entry.Name -cne $Leaf -or $entry.PSIsContainer -ne $Directory) { throw 'Ambiguous item.' }
    $entry.FullName
}

function Get-Hash([string]$Path) {
    $stream = [IO.File]::OpenRead($Path)
    try {
        $sha = [Security.Cryptography.SHA256]::Create()
        try {
            [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '').ToLowerInvariant()
        } finally {
            $sha.Dispose()
        }
    } finally {
        $stream.Dispose()
    }
}

function Get-Manifest([string]$Box, [string]$Pin) {
    $path = Existing-Node $Box 'authorized.txt' $false
    if ((Get-Item -LiteralPath $path).Length -gt 65536) { throw 'Manifest too large.' }
    if ((Get-Hash $path) -cne $Pin) { throw 'Manifest digest mismatch.' }
    $lines = [IO.File]::ReadAllLines($path, [Text.UTF8Encoding]::new($false, $true))
    if ($lines.Count -lt 1 -or $lines.Count -gt 256) { throw 'Manifest item limit.' }
    $files = [Collections.Generic.Dictionary[string,string]]::new([StringComparer]::OrdinalIgnoreCase)
    $total = 0L
    $pattern = '^([0-9a-f]{64}) ([1-9][0-9]{0,7}) ((tools|config)/[A-Za-z0-9._-]+[.](py|json|lua|txt))$'
    foreach ($line in $lines) {
        if ($line -cnotmatch $pattern) {
            throw 'Malformed inventory entry.'
        }
        $name = $Matches[3]
        $total += [long]$Matches[2]
        if ($files.ContainsKey($name) -or $total -gt 16777216) { throw 'Duplicate name or payload too large.' }
        $files.Add($name, $line)
    }
    $files
}

function Assert-Payload([string]$Tree, $Plan) {
    $count = 0
    foreach ($branch in Get-ChildItem -LiteralPath $Tree -Force) {
        Assert-Real $branch
        if (!$branch.PSIsContainer -or $branch.Name -cnotin @('tools', 'config')) { throw 'Unknown root.' }
        $children = @(Get-ChildItem -LiteralPath $branch.FullName -Force)
        if ($children.Count -eq 0) { throw 'Empty branch.' }
        foreach ($part in $children) {
            Assert-Real $part
            $relative = $branch.Name + '/' + $part.Name
            if ($part.PSIsContainer -or !$Plan.ContainsKey($relative)) { throw 'Unexpected member.' }
            if ($part.Length -gt 16777216) { throw 'Oversize member.' }
            $actual = (Get-Hash $part.FullName) + ' ' + $part.Length + ' ' + $relative
            if ($actual -cne $Plan[$relative]) { throw 'Member mismatch.' }
            $count++
        }
    }
    if ($count -ne $Plan.Count) { throw 'Incomplete payload.' }
}

function Clear-ReadOnlyTree([string]$Root) {
    $rootItem = Get-Item -LiteralPath $Root -Force
    Assert-Real $rootItem
    if ($rootItem.Attributes -band [IO.FileAttributes]::ReadOnly) {
        $rootItem.Attributes = ($rootItem.Attributes -band (-bnot [IO.FileAttributes]::ReadOnly))
    }
    foreach ($entry in @(Get-ChildItem -LiteralPath $Root -Recurse -Force)) {
        Assert-Real $entry
        if ($entry.Attributes -band [IO.FileAttributes]::ReadOnly) {
            $entry.Attributes = ($entry.Attributes -band (-bnot [IO.FileAttributes]::ReadOnly))
        }
    }
}

function Invoke-Transition([string]$Box, [string]$Game, $Plan) {
    $from = $Box
    $to = $Game
    if ($Operation -eq 'Rollback') {
        $from = $Game
        $to = $Box
    }
    $sourcePath = Join-Path -Path $from -ChildPath 'ZenithTools'
    $destination = Join-Path -Path $to -ChildPath 'ZenithTools'
    if (!(Test-Path -LiteralPath $sourcePath)) {
        if ($Idempotent -and (Test-Path -LiteralPath $destination)) {
            $existingDest = Existing-Node $to 'ZenithTools' $true
            Assert-Payload $existingDest $Plan
            Write-Output ($Operation + ' already applied (idempotent). verified. Rehearsal only. Files: ' + $Plan.Count)
            return
        }
        throw 'No generation in source.'
    }
    $source = Existing-Node $from 'ZenithTools' $true
    foreach ($item in @(Get-ChildItem -LiteralPath $to -Force)) {
        if ($item.Name -ieq 'ZenithTools') { throw 'Destination exists.' }
    }
    Assert-Payload $source $Plan
    Clear-ReadOnlyTree $source
    [IO.Directory]::Move($source, $destination)
    try {
        if ($SimulatePostMoveFailure) {
            throw 'Simulated post-move verification failure.'
        }
        Assert-Payload (Existing-Node $to 'ZenithTools' $true) $Plan
        if (Test-Path -LiteralPath $source) { throw 'Unexpected second copy.' }
    } catch {
        $verifyError = $_
        if ((Test-Path -LiteralPath $destination) -and !(Test-Path -LiteralPath $source)) {
            Clear-ReadOnlyTree $destination
            [IO.Directory]::Move($destination, $source)
        }
        throw $verifyError
    }
    Write-Output ($Operation + ' verified. Rehearsal only. Files: ' + $Plan.Count)
}

if ($Rehearsal -cnotmatch '^[0-9a-f]{32}$' -or $ManifestSha256 -cnotmatch '^[0-9a-f]{64}$') {
    throw 'A rehearsal identifier and approved manifest hash are required.'
}
if (!$Operation) { throw 'Select an explicit rehearsal operation.' }
$parent = [IO.DirectoryInfo]::new($PSScriptRoot)
while ($null -ne $parent) {
    if ($parent.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Linked rehearsal parent.' }
    $parent = $parent.Parent
}
$box = Existing-Node $PSScriptRoot ('simulation-' + $Rehearsal) $true
$game = Existing-Node $box 'isolated-game' $true
$lockPath = Existing-Node $box 'rehearsal.lock' $false
$lock = [IO.File]::Open($lockPath, [IO.FileMode]::Open, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
try {
    $key = Existing-Node $box 'rehearsal.txt' $false
    if ((Get-Item -LiteralPath $key).Length -ne 32 -or [IO.File]::ReadAllText($key) -cne $Rehearsal) {
        throw 'Rehearsal mismatch.'
    }
    $plan = Get-Manifest $box $ManifestSha256
    Invoke-Transition $box $game $plan
} finally {
    $lock.Dispose()
}
