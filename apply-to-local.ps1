# 【职责】按发布清单安装已登记的正常客户端配套源码和档位，保留本机手工修改。
# 【入口】指定独立的 GameRoot，也可先 DryRun；每笔写入记录其原件与新内容。
# 【不变量】提交前校验所有输入，原版客户端本体与未登记文件永不覆写。
# 【复核】真实发布树、完整安装、手改冲突和回滚后逐文件、逐目录比较。
[CmdletBinding()]
param([string]$GameRoot = 'E:\疾风之刃', [switch]$DryRun)
. (Join-Path $PSScriptRoot 'tools/overlay-common.ps1')
$repo = Resolve-OverlayRoot $PSScriptRoot
$game = Resolve-OverlayRoot $GameRoot
if ($repo -eq $game) {
    throw 'GameRoot must not be the overlay checkout itself.'
}
# The old checkout config is legacy and is never an installation source.
# Leave its Git history untouched; install only the credential-free template.
function Overlay-Source([string]$Relative) {
    if ($Relative -ceq 'kritika_test/systemconfig.xml') {
        return (Checked-Child $repo 'tools/templates/systemconfig.xml')
    }
    return (Checked-Child $repo $Relative)
}
function Get-NewOverlayParents([string]$Game, $Expected) {
    $newParents = @{}
    foreach ($rel in $Expected.Keys) {
        foreach ($parent in (Overlay-RelativeParents $rel)) {
            if (![IO.Directory]::Exists((Checked-Child $Game $parent))) {
                $newParents[$parent] = $true
            }
        }
    }
    return ($newParents.Keys | Sort-Object)
}

function Prepare-OverlayFile([string]$Game, [string]$Backup, [string]$Relative, [string]$Sha) {
    $src = Overlay-Source $Relative
    $dst = Checked-Child $Game $Relative
    $old = File-Sha $dst
    $stage = Checked-Child $Backup ('staged/' + $Relative)
    Install-Bytes $src $stage
    if ((File-Sha $stage) -cne $Sha) {
        throw "Source changed while preparing: $Relative"
    }
    if ($null -ne $old) {
        $copy = Checked-Child $Backup ('original/' + $Relative)
        Install-Bytes $dst $copy
        if ((File-Sha $copy) -cne $old) {
            throw "Local file changed while backing up: $Relative"
        }
        if ($Relative -ceq 'kritika_test/systemconfig.xml') {
            Preserve-LocalLogin $copy $stage
        }
    }
    return [ordered]@{
        path = $Relative
        before = $old
        after = (File-Sha $stage)
    }
}

function Install-OverlayJournal([string]$Game, [string]$Backup, $Entries) {
    foreach ($e in $Entries) {
        $dst = Checked-Child $Game $e.path
        if ((File-Sha $dst) -cne $e.before) {
            throw ("Local file changed before installation: " + $e.path)
        }
        if ($e.before -ceq $e.after) {
            continue
        }
        $stage = Checked-Child $Backup ('staged/' + $e.path)
        Install-Bytes $stage $dst
        if ((File-Sha $dst) -cne $e.after) {
            throw ("Post-copy verification failed: " + $e.path)
        }
    }
}

$expected = @{}
foreach ($line in [IO.File]::ReadAllLines((Join-Path $repo 'overlay.sha256'))) {
    if ($line -cnotmatch '^([a-f0-9]{64})  (.+)$') {
        throw 'Invalid overlay.sha256 line.'
    }
    $sha = $Matches[1]
    $rel = $Matches[2]
    Validate-Rel $rel
    $src = Overlay-Source $rel
    $null = Checked-Child $game $rel
    if ($expected.ContainsKey($rel) -or (File-Sha $src) -cne $sha) {
        throw "Duplicate or checksum mismatch: $rel"
    }
    $expected[$rel] = $sha
}
if (!$expected.Count) {
    throw 'Empty overlay manifest.'
}
foreach ($sub in @('kritika_test', 'Resource')) {
    $dir = Checked-Child $repo $sub
    foreach ($item in Get-ChildItem -LiteralPath $dir -File -Force -Recurse) {
        if ($item.Name -eq '.gitkeep') {
            continue
        }
        $rel = $sub + '/' + $item.FullName.Substring($dir.Length + 1).Replace('\', '/')
        if ($rel -ceq 'kritika_test/systemconfig.xml') {
            continue
        }
        if (!$expected.ContainsKey($rel)) {
            throw "Unlisted overlay file: $rel"
        }
    }
}
if ($DryRun) {
    foreach ($rel in ($expected.Keys | Sort-Object)) {
        Write-Output "[DRY-RUN] $rel"
    }
    return
}
$lock = Open-OverlayLock $game
try {
    Assert-ClientIdle $game
    $id = (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + (New-OverlayToken)
    $backup = Checked-Child $game ('overlay-backups/' + $id)
    $null = [IO.Directory]::CreateDirectory($backup)
    $journal = [ordered]@{
        version = 2
        root = $game
        state = 'preparing'
        files = @()
        createdDirectories = @()
    }
    $journal.createdDirectories = @(Get-NewOverlayParents $game $expected)
    $file = Join-Path $backup 'manifest.json'
    foreach ($rel in ($expected.Keys | Sort-Object)) {
        $journal.files += (Prepare-OverlayFile $game $backup $rel $expected[$rel])
    }
    $journal.state = 'staged'
    Save-Journal $file $journal
    try {
        Install-OverlayJournal $game $backup $journal.files
        $journal.state = 'installed'
        Save-Journal $file $journal
    } catch {
        Write-Warning (('Apply stopped. To restore unchanged installed files, use ' + `
            'rollback-local.ps1 -BackupDir "') + $backup + '".')
        throw
    }
    Write-Output ("Applied. BackupDir: " + $backup)
    Write-Output ('Native launcher source/profiles installed. Existing EXE, ' + `
        'option.xml and locally generated fast_overlay_p4 were not ' + `
        'changed.')
} finally {
    $lock.Dispose()
}
