# 【模块职责】在显式隔离目标内验证并旁路预置已核准的小型自有工具；安装、回滚和故障演练只接受脚本旁的合成树。
# 【上游入口与下游输出】经 Install 或 Rollback 接收合成标记和带外摘要；仅写独立世代与活动记录。
# 【线程模型与不变量】独占租约下先验后切；状态单文件切换、旧世代只读；不运行包中工具。
# 【安全修改指南（供人类与轻量 AI 阅读）】真实激活未获实机证明，绝不能去掉合成模式边界。
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][ValidateSet('Install','Rollback')][string]$Action,
    [Parameter(Mandatory=$true)][string]$Root,
    [Parameter(Mandatory=$true)][string]$FixtureToken,
    [string]$Package,
    [string]$ApprovedSha256,
    [switch]$SyntheticOnly,
    [switch]$RetainReleases,
    [ValidateSet("none","install","rollback")][string]$FixturePause = "none"
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

function FileSha([string]$Path) {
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
function NoLink($Item) {
    $hasLinkType = $null -ne $Item.PSObject.Properties['LinkType'] -and [bool]$Item.LinkType
    if (($Item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $hasLinkType) {
        throw 'Links and reparse nodes are not accepted.'
    }
    return $Item
}
function ExistingRoot([string]$InputPath) {
    if ($InputPath -notmatch '^(?:[A-Za-z]:[\\/]|/)' -or $InputPath.StartsWith('//')) {
        throw 'Use an explicit absolute local directory.'
    }
    $full = [IO.Path]::GetFullPath($InputPath)
    for ($parent = $full; $parent; $parent = [IO.Path]::GetDirectoryName($parent)) {
        $node = NoLink (Get-Item -LiteralPath $parent -Force)
        if (!$node.PSIsContainer) { throw 'Expected directory.' }
    }
    $full
}
function Child([string]$Base, [string]$Rel) {
    if ($Rel -cnotmatch '^[A-Za-z0-9][A-Za-z0-9._/-]{0,159}$') { throw 'Unsafe ASCII path.' }
    $current = $Base
    foreach ($segment in $Rel.Split('/')) {
        if (!$segment -or $segment -eq '.' -or $segment -eq '..' -or $segment.EndsWith('.') -or
            $segment -match '^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:[.]|$)') {
            throw 'Unsafe path component.'
        }
        $current = Join-Path $current $segment
        $item = Get-Item -LiteralPath $current -Force -ErrorAction SilentlyContinue
        if ($null -ne $item) { $null = NoLink $item }
    }
    $current
}
function CheckTree([string]$Dir, [string]$Expected) {
    $manifest = Child $Dir 'manifest.tsv'
    $set = [Collections.Generic.Dictionary[string,string]]::new([StringComparer]::OrdinalIgnoreCase)
    $manifestItem = NoLink (Get-Item -LiteralPath $manifest -Force)
    if ($manifestItem.PSIsContainer -or $manifestItem.Length -gt 8192) { throw 'Oversized manifest.' }
    if ((FileSha $manifest) -cne $Expected) { throw 'Unapproved or damaged manifest.' }
    $bytesDeclared = 0L
    foreach ($line in [IO.File]::ReadAllLines($manifest)) {
        if ($line -cnotmatch '^([0-9a-f]{64}) ([0-9]{1,8}) (tools/[A-Za-z0-9._/-]+[.](?:txt|json|ps1|py))$') {
            throw 'Invalid file declaration.'
        }
        $digest = $Matches[1]
        $size = [long]$Matches[2]
        $rel = $Matches[3]
        $bytesDeclared += $size
        if ($bytesDeclared -gt 16777216) { throw 'Package exceeds synthetic size limit.' }
        $member = NoLink (Get-Item -LiteralPath (Child $Dir $rel) -Force)
        if ($member.PSIsContainer -or $member.Length -ne $size -or (FileSha $member.FullName) -cne $digest) {
            throw 'Incomplete or damaged member.'
        }
        $set.Add($rel, $digest)
        if ($set.Count -gt 32) { throw 'Too many members.' }
    }
    if (!$set.Count) { throw 'Empty package.' }
    $set.Add('manifest.tsv', $Expected)
    InspectTree $Dir $Dir $set
    $set
}
function InspectTree([string]$RootPath, [string]$At, $Set) {
    foreach ($entry in Get-ChildItem -LiteralPath $At -Force) {
        $null = NoLink $entry
        $rel = $entry.FullName.Substring($RootPath.Length + 1).Replace('\','/')
        $null = Child $RootPath $rel
        if ($entry.PSIsContainer) {
            $matching = @($Set.Keys | Where-Object { $_.StartsWith($rel + '/', [StringComparison]::Ordinal) })
            if (!$matching.Count) { throw 'Unlisted directory.' }
            InspectTree $RootPath $entry.FullName $Set
        } elseif (!$Set.ContainsKey($rel) -or -not @($Set.Keys).Contains($rel)) {
            throw 'Unlisted file or inconsistent casing.'
        }
    }
}
function WriteNew([string]$Path, [string]$Value) {
    $output = [IO.File]::Open($Path, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
    try {
        $bytes = [Text.Encoding]::ASCII.GetBytes($Value)
        $output.Write($bytes, 0, $bytes.Length)
        $output.Flush($true)
    } finally { $output.Dispose() }
}
function CopyNew([string]$Source, [string]$Target) {
    $null = [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($Target))
    $inputStream = [IO.File]::OpenRead($Source)
    try {
        $output = [IO.File]::Open($Target, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
        try {
            $inputStream.CopyTo($output)
            $output.Flush($true)
        } finally { $output.Dispose() }
    } finally { $inputStream.Dispose() }
}
function RemoveFile([string]$Path) {
    if (![IO.File]::Exists($Path)) { return }
    $item = NoLink (Get-Item -LiteralPath $Path -Force)
    if ($item.Attributes -band [IO.FileAttributes]::ReadOnly) {
        [IO.File]::SetAttributes($Path, [IO.FileAttributes]::Normal)
    }
    [IO.File]::Delete($Path)
}
function ClearReadOnly([string]$Dir) {
    $rootItem = NoLink (Get-Item -LiteralPath $Dir -Force)
    if ($rootItem.Attributes -band [IO.FileAttributes]::ReadOnly) {
        $rootItem.Attributes = [IO.FileAttributes]::Directory
    }
    foreach ($entry in Get-ChildItem -LiteralPath $Dir -Force) {
        $null = NoLink $entry
        if ($entry.PSIsContainer) {
            ClearReadOnly $entry.FullName
        } elseif ($entry.Attributes -band [IO.FileAttributes]::ReadOnly) {
            [IO.File]::SetAttributes($entry.FullName, [IO.FileAttributes]::Normal)
        }
    }
}
function RemoveDir([string]$Path) {
    if (![IO.Directory]::Exists($Path)) { return }
    ClearReadOnly $Path
    [IO.Directory]::Delete($Path, $true)
}
function SweepResiduals([string]$At) {
    foreach ($entry in Get-ChildItem -LiteralPath $At -Force) {
        if ($entry.Name -cnotmatch '^(?:stage|commit|old)-') { continue }
        $null = NoLink $entry
        if ($entry.PSIsContainer) { RemoveDir $entry.FullName } else { RemoveFile $entry.FullName }
    }
}
function ReclaimReleases([string]$At, [string]$KeepDigest) {
    $keepName = if ($KeepDigest -ne '-') { 'release-' + $KeepDigest } else { '' }
    foreach ($entry in Get-ChildItem -LiteralPath $At -Force) {
        if (!$entry.PSIsContainer -or $entry.Name -cnotmatch '^release-[0-9a-f]{64}$') { continue }
        if ($keepName -and $entry.Name -ceq $keepName) { continue }
        RemoveDir $entry.FullName
    }
}
function SetActive([string]$At, [string]$Selection) {
    $pointer = Child $At 'active.ref'
    $pending = Child $At ('commit-' + [Guid]::NewGuid().ToString('N'))
    $spare = $null
    try {
        WriteNew $pending $Selection
        if ([IO.File]::Exists($pointer)) {
            $spare = Child $At ('old-' + [Guid]::NewGuid().ToString('N'))
            [IO.File]::Replace($pending, $pointer, $spare)
            RemoveFile $spare
        } else {
            [IO.File]::Move($pending, $pointer)
        }
    } finally {
        RemoveFile $pending
        if ($null -ne $spare) { RemoveFile $spare }
    }
}

function ReadSelection([string]$At) {
    $pointer = Child $At 'active.ref'
    if (![IO.File]::Exists($pointer)) { return @('-', '-') }
    $saved = [IO.File]::ReadAllText($pointer)
    if ($saved -cnotmatch '^(-|[0-9a-f]{64})[|](-|[0-9a-f]{64})$') { throw 'Invalid selection state.' }
    if ($Matches[1] -eq '-' -and $Matches[2] -ne '-') { throw 'Invalid previous version.' }
    if ($Matches[1] -ne '-' -and $Matches[1] -ceq $Matches[2]) { throw 'Repeated version in selection.' }
    @([string]$Matches[1], [string]$Matches[2])
}
function CheckRelease([string]$At, [string]$Digest) {
    if ($Digest -ne '-') { $null = CheckTree (Child $At ('release-' + $Digest)) $Digest }
}
function PauseFixture([string]$Point) {
    if ($FixturePause -eq $Point) {
        Write-Output 'FIXTURE_READY_BEFORE_COMMIT'
        [Console]::Out.Flush()
        Start-Sleep -Seconds 20
    }
}
function InvokeRollback([string]$RootPath, [string]$Current, [string]$Previous) {
    if ($Current -eq '-') {
        if (!$RetainReleases) {
            RemoveFile (Child $RootPath 'active.ref')
            ReclaimReleases $RootPath '-'
        }
        Write-Output 'Synthetic selection already empty; rollback is idempotent.'
        return
    }
    CheckRelease $RootPath $Previous
    PauseFixture 'rollback'
    if ($RetainReleases) {
        SetActive $RootPath ($Previous + '|-')
        Write-Output 'Synthetic previous selection restored; immutable releases retained.'
        return
    }
    if ($Previous -eq '-') {
        RemoveFile (Child $RootPath 'active.ref')
    } else {
        SetActive $RootPath ($Previous + '|-')
    }
    ReclaimReleases $RootPath $Previous
    Write-Output 'Synthetic previous selection restored; unreferenced releases reclaimed.'
}
function InvokeInstall([string]$RootPath, [string]$FixtureParent, [string]$Current) {
    if ($ApprovedSha256 -cnotmatch '^[0-9a-f]{64}$') { throw 'Explicit approved digest required.' }
    if ($Current -ceq $ApprovedSha256) {
        CheckRelease $RootPath $ApprovedSha256
        Write-Output 'Synthetic version already active; install is idempotent.'
        return
    }
    $sourcePath = ExistingRoot $Package
    if ([IO.Path]::GetDirectoryName($sourcePath) -cne $FixtureParent -or $sourcePath -eq $RootPath) {
        throw 'Only a separate direct fixture package directory is accepted.'
    }
    $files = CheckTree $sourcePath $ApprovedSha256
    $version = Child $RootPath ('release-' + $ApprovedSha256)
    if (Test-Path -LiteralPath $version) {
        # Resume after a cut between same-parent staging and pointer commit; never overwrite.
        CheckRelease $RootPath $ApprovedSha256
    } else {
        $stage = Child $RootPath ('stage-' + [Guid]::NewGuid().ToString('N'))
        $null = New-Item -ItemType Directory -Path $stage
        try {
            foreach ($entry in ($files.Keys | Sort-Object)) {
                CopyNew (Child $sourcePath $entry) (Child $stage $entry)
            }
            $null = CheckTree $stage $ApprovedSha256
            [IO.Directory]::Move($stage, $version)
        } finally {
            RemoveDir $stage
        }
    }
    PauseFixture 'install'
    SetActive $RootPath ($ApprovedSha256 + '|' + $Current)
    Write-Output 'Synthetic immutable generation verified and selected.'
}

if (!$SyntheticOnly) {
    throw 'No real activation: Windows PowerShell 5.1 and local filesystem behavior have not been exercised.'
}
if ($FixtureToken -cnotmatch '^[0-9a-f]{32}$') { throw 'Invalid synthetic fixture token.' }
$fixtureParent = ExistingRoot (Join-Path $PSScriptRoot 'synthetic-test')
$rootPath = ExistingRoot $Root
if ($rootPath -cne (Join-Path $fixtureParent 'deploy')) {
    throw 'Only the script-local synthetic root is accepted.'
}
$marker = Child $rootPath 'zenith-synthetic-root'
if ([IO.File]::ReadAllText($marker) -cne $FixtureToken) { throw 'Synthetic root authorization mismatch.' }
$lockPath = Child $rootPath 'sidecar.lock'
try {
    $lock = [IO.File]::Open($lockPath, [IO.FileMode]::Open, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
} catch [IO.IOException] {
    throw ('Exclusive sidecar lock is being used by another process: ' + $_.Exception.Message)
}
try {
    SweepResiduals $rootPath
    $current, $previous = ReadSelection $rootPath
    CheckRelease $rootPath $current
    if ($Action -eq 'Rollback') {
        InvokeRollback $rootPath $current $previous
        return
    }
    InvokeInstall $rootPath $fixtureParent $current
} finally {
    $lock.Dispose()
}
