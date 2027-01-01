# 【模块职责】逐行解析并校验 overlay.sha256 清单路径规范、防穿越与逐文件 SHA-256 摘要。
# 【上游入口与下游输出】接收清单路径、根目录与可选未登记文件检查开关；输出机器可读 JSON 摘要与退出码。
# 【线程模型与不变量】单进程只读校验；拒绝重解析点、路径穿越与重复条目，不修改任何仓库或游戏文件。
# 【安全修改指南（供人类与轻量 AI 阅读）】须兼容 Windows PowerShell 5.1 与 PowerShell 7，全程使用 -LiteralPath。

[CmdletBinding()]
param(
    [string]$ManifestPath = '',
    [string]$RootDir = '',
    [switch]$CheckExtraFiles,
    [switch]$UseTemplateSourceMap,
    [string]$OutputJsonPath = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Get-FileSha256Hex([string]$Path) {
    $stream = [IO.File]::OpenRead($Path)
    try {
        $sha = [Security.Cryptography.SHA256]::Create()
        try {
            return [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '').ToLowerInvariant()
        } finally {
            $sha.Dispose()
        }
    } finally {
        $stream.Dispose()
    }
}

function Assert-RealDirectory([string]$Path, [string]$Label) {
    if (!(Test-Path -LiteralPath $Path -PathType Container)) {
        throw ($Label + ' directory does not exist: ' + $Path)
    }
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw ($Label + ' must not be a link or reparse point: ' + $Path)
    }
    return [IO.Path]::GetFullPath($item.FullName)
}

function Resolve-SafeOverlayPath([string]$RootFull, [string]$Relative) {
    if ([string]::IsNullOrWhiteSpace($Relative) -or $Relative.Contains('\') -or $Relative.Contains(':')) {
        return $null
    }
    if ([IO.Path]::IsPathRooted($Relative) -or $Relative -match '(^|/)(\.{1,2}|)(/|$)') {
        return $null
    }
    $invalidChars = [IO.Path]::GetInvalidFileNameChars()
    $current = $RootFull
    foreach ($part in $Relative.Split('/')) {
        if ($part.IndexOfAny($invalidChars) -ge 0) {
            return $null
        }
        $current = Join-Path -Path $current -ChildPath $part
        $entry = Get-Item -LiteralPath $current -Force -ErrorAction SilentlyContinue
        if ($null -ne $entry -and ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            return $null
        }
    }
    $full = [IO.Path]::GetFullPath($current)
    $prefix = $RootFull.TrimEnd([IO.Path]::DirectorySeparatorChar, [IO.Path]::AltDirectorySeparatorChar) + [IO.Path]::DirectorySeparatorChar
    if (!$full.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) {
        return $null
    }
    return $full
}

function Resolve-OverlaySourcePath([string]$RootFull, [string]$Relative, [bool]$MapTemplates) {
    if ($MapTemplates -and ($Relative -ceq 'kritika_test/systemconfig.xml')) {
        return (Resolve-SafeOverlayPath $RootFull 'tools/templates/systemconfig.xml')
    }
    return (Resolve-SafeOverlayPath $RootFull $Relative)
}

function Add-ExtraFiles([string]$RootFull, [string]$ManifestFull, $ExpectedSet, $TopDirs, $Extras) {
    $rootPrefix = $RootFull.TrimEnd([IO.Path]::DirectorySeparatorChar, [IO.Path]::AltDirectorySeparatorChar) + [IO.Path]::DirectorySeparatorChar
    foreach ($dirName in $TopDirs) {
        $dirPath = Join-Path -Path $RootFull -ChildPath $dirName
        if (!(Test-Path -LiteralPath $dirPath -PathType Container)) {
            continue
        }
        foreach ($item in @(Get-ChildItem -LiteralPath $dirPath -Recurse -File -Force)) {
            if ($item.Name -eq '.gitkeep') {
                continue
            }
            $full = [IO.Path]::GetFullPath($item.FullName)
            if ($full -ieq $ManifestFull) {
                continue
            }
            $rel = $full.Substring($rootPrefix.Length).Replace('\', '/')
            if (!$ExpectedSet.Contains($rel)) {
                $Extras.Add($rel)
            }
        }
    }
}

if ([string]::IsNullOrWhiteSpace($ManifestPath)) {
    $repoRoot = Split-Path -Path (Split-Path -Path $PSScriptRoot -Parent) -Parent
    $ManifestPath = Join-Path -Path $repoRoot -ChildPath 'overlay.sha256'
}
if (!(Test-Path -LiteralPath $ManifestPath -PathType Leaf)) {
    throw ('Overlay manifest not found: ' + $ManifestPath)
}
$manifestItem = Get-Item -LiteralPath $ManifestPath -Force
if ($manifestItem.Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw ('Overlay manifest must not be a link: ' + $ManifestPath)
}
$manifestFull = [IO.Path]::GetFullPath($manifestItem.FullName)

if ([string]::IsNullOrWhiteSpace($RootDir)) {
    $RootDir = Split-Path -Path $manifestFull -Parent
}
$rootFull = Assert-RealDirectory $RootDir 'Overlay root'

$rawLines = [IO.File]::ReadAllLines($manifestFull, [Text.UTF8Encoding]::new($false, $true))
$expectedSet = New-Object 'Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
$topDirs = New-Object 'Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
$missing = New-Object 'Collections.Generic.List[string]'
$mismatched = New-Object 'Collections.Generic.List[object]'
$malformed = New-Object 'Collections.Generic.List[string]'
$unsafePaths = New-Object 'Collections.Generic.List[string]'
$duplicates = New-Object 'Collections.Generic.List[string]'
$total = 0
$matched = 0

for ($idx = 0; $idx -lt $rawLines.Count; $idx++) {
    $line = $rawLines[$idx]
    if ($idx -eq 0 -and $line.Length -gt 0 -and $line[0] -eq [char]0xFEFF) {
        $line = $line.Substring(1)
    }
    if ([string]::IsNullOrWhiteSpace($line)) {
        continue
    }
    $total++
    if ($line -cnotmatch '^([0-9a-fA-F]{64})  (.+)$') {
        $malformed.Add(('line ' + ($idx + 1) + ': ' + $line))
        continue
    }
    $expectedHash = $Matches[1].ToLowerInvariant()
    $relPath = $Matches[2]
    $safeFull = Resolve-OverlaySourcePath $rootFull $relPath ([bool]$UseTemplateSourceMap)
    if ($null -eq $safeFull) {
        $unsafePaths.Add($relPath)
        continue
    }
    if (!$expectedSet.Add($relPath)) {
        $duplicates.Add($relPath)
        continue
    }
    $slashIndex = $relPath.IndexOf('/')
    if ($slashIndex -gt 0) {
        $null = $topDirs.Add($relPath.Substring(0, $slashIndex))
    }
    if (!(Test-Path -LiteralPath $safeFull -PathType Leaf)) {
        $missing.Add($relPath)
        continue
    }
    $actualHash = Get-FileSha256Hex $safeFull
    if ($actualHash -cne $expectedHash) {
        $mismatched.Add([ordered]@{
            path = $relPath
            expected = $expectedHash
            actual = $actualHash
        })
        continue
    }
    $matched++
}

$extraFiles = New-Object 'Collections.Generic.List[string]'
if ($CheckExtraFiles) {
    Add-ExtraFiles $rootFull $manifestFull $expectedSet $topDirs $extraFiles
}

$isPass = ($total -gt 0) -and ($matched -eq $total) -and
    ($missing.Count -eq 0) -and ($mismatched.Count -eq 0) -and
    ($malformed.Count -eq 0) -and ($unsafePaths.Count -eq 0) -and
    ($duplicates.Count -eq 0) -and ($extraFiles.Count -eq 0)

$statusText = 'fail'
if ($isPass) {
    $statusText = 'pass'
}
$report = [ordered]@{
    status = $statusText
    manifest_path = $manifestFull
    root_dir = $rootFull
    total = $total
    matched = $matched
    missing_count = $missing.Count
    mismatched_count = $mismatched.Count
    malformed_count = $malformed.Count
    unsafe_path_count = $unsafePaths.Count
    duplicate_count = $duplicates.Count
    extra_count = $extraFiles.Count
    check_extra_files = [bool]$CheckExtraFiles
    use_template_source_map = [bool]$UseTemplateSourceMap
    missing = $missing.ToArray()
    mismatched = $mismatched.ToArray()
    malformed = $malformed.ToArray()
    unsafe_paths = $unsafePaths.ToArray()
    duplicates = $duplicates.ToArray()
    extra_files = $extraFiles.ToArray()
}

$json = $report | ConvertTo-Json -Depth 5
if (![string]::IsNullOrWhiteSpace($OutputJsonPath)) {
    [IO.File]::WriteAllText($OutputJsonPath, $json + "`n", [Text.UTF8Encoding]::new($false))
}
Write-Output $json
if ($isPass) {
    exit 0
}
exit 1
