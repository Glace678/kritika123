# 【职责】按已落盘安装账本恢复旧文件，并仅清理本次新建且仍为空的目录。
# 【入口】支持旧版与新版备份；只接受选定 GameRoot 下的直接备份目录。
# 【不变量】先检查完整账本与手改冲突；绝不递归删除，不删除原有或非空目录。
# 【复核】回放旧账本、安装后新增文件、保留手改与完全恢复的真实隔离安装。
[CmdletBinding()]
param([Parameter(Mandatory = $true)][string]$BackupDir, [string]$GameRoot = 'E:\疾风之刃', [switch]$DryRun)
. (Join-Path $PSScriptRoot 'tools/overlay-common.ps1')
function Get-RollbackParents([string]$Game, [string]$Backup, $Entries) {
    $seen = @{}
    $allowedParents = @{}
    foreach ($e in $Entries) {
        Validate-Rel $e.path
        if ($seen.ContainsKey($e.path) -or $e.after -cnotmatch '^[0-9a-f]{64}$' -or ($null -ne $e.before -and `
            $e.before -cnotmatch '^[0-9a-f]{64}$')) {
            throw 'Invalid backup manifest.'
        }
        $seen[$e.path] = $true
        foreach ($parent in (Overlay-RelativeParents $e.path)) {
            $allowedParents[$parent] = $true
        }
        $dst = Checked-Child $Game $e.path
        $now = File-Sha $dst
        if ($now -cne $e.after -and $now -cne $e.before) {
            throw ('Modified after installation; keeping local changes: ' + $e.path)
        }
        if ($null -ne $e.before -and (File-Sha (Checked-Child $Backup ('original/' + $e.path))) -cne $e.before) {
            throw ('Damaged backup: ' + $e.path)
        }
    }
    return $allowedParents
}

function Restore-OverlayEntries([string]$Game, [string]$Backup, $Entries, [switch]$DryRun) {
    foreach ($e in $Entries) {
        $dst = Checked-Child $Game $e.path
        $now = File-Sha $dst
        if ($now -ceq $e.before) {
            continue
        }
        if ($now -cne $e.after) {
            throw ('Concurrent change; stopping: ' + $e.path)
        }
        if ($DryRun) {
            Write-Output ('[DRY-RUN] restore ' + $e.path)
            continue
        }
        if ($null -eq $e.before) {
            [IO.File]::Delete($dst)
        } else {
            Install-Bytes (Checked-Child $Backup ('original/' + $e.path)) $dst
        }
        if ((File-Sha $dst) -cne $e.before) {
            throw ('Rollback verification failed: ' + $e.path)
        }
    }
}

function Remove-EmptyOverlayParents([string]$Game, $Created) {
    foreach ($parent in ($Created | Sort-Object -Property Length -Descending)) {
        $dir = Checked-Child $Game $parent
        if ([IO.Directory]::Exists($dir) -and [IO.Directory]::GetFileSystemEntries($dir).Length -eq 0) {
            [IO.Directory]::Delete($dir, $false)
        }
    }
}

$game = Resolve-OverlayRoot $GameRoot
$backup = Resolve-OverlayRoot $BackupDir
$backupParent = Checked-Child $game 'overlay-backups'
if ([IO.Path]::GetDirectoryName($backup) -ne $backupParent) {
    throw 'BackupDir must be a direct child of GameRoot/overlay-backups.'
}
$file = Checked-Child $backup 'manifest.json'
$lock = $null
try {
    if (!$DryRun) {
        $lock = Open-OverlayLock $game
        Assert-ClientIdle $game
    }
    $journal = Get-Content -Raw -Encoding UTF8 -LiteralPath $file | ConvertFrom-Json
    if ($journal.version -notin @(1, 2) -or $journal.root -ne $game -or $journal.state -notin @('staged', 'installed', `
        'rolled-back')) {
        throw 'Unsupported or unrelated backup.'
    }
    $allowedParents = Get-RollbackParents $game $backup $journal.files
    $created = @()
    if ($journal.version -eq 2) {
        $created = @($journal.createdDirectories)
        foreach ($parent in $created) {
            # Only exact ancestors of validated file paths may be removed (including their two root names).
            if (!$allowedParents.ContainsKey($parent)) {
                throw ("Directory is not a parent of an installed file: " + $parent)
            }
            $null = Checked-Child $game $parent
        }
    }
    Restore-OverlayEntries $game $backup $journal.files -DryRun:$DryRun
    if (!$DryRun) {
        Remove-EmptyOverlayParents $game $created
    }
    if (!$DryRun) {
        $journal.state = 'rolled-back'
        Save-Journal $file $journal
        Write-Output ('Rollback verified. Local EXE and fast_overlay_p4 were not ' + `
            'changed; rebuild the EXE from the restored source if needed.')
    }
} finally {
    if ($null -ne $lock) {
        $lock.Dispose()
    }
}
