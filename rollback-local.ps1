[CmdletBinding()]
param([Parameter(Mandatory = $true)][string]$BackupDir, [string]$GameRoot = 'E:\疾风之刃', [switch]$DryRun)
. (Join-Path $PSScriptRoot 'tools/overlay-common.ps1')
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
    if ($journal.version -ne 1 -or $journal.root -ne $game -or $journal.state -notin @('staged', 'installed', `
        'rolled-back')) {
        throw 'Unsupported or unrelated backup.'
    }
    $seen = @{}
    foreach ($e in $journal.files) {
        Validate-Rel $e.path
        if ($seen.ContainsKey($e.path) -or $e.after -cnotmatch '^[0-9a-f]{64}$' -or ($null -ne $e.before -and `
            $e.before -cnotmatch '^[0-9a-f]{64}$')) {
            throw 'Invalid backup manifest.'
        }
        $seen[$e.path] = $true
        $dst = Checked-Child $game $e.path
        $now = File-Sha $dst
        if ($now -cne $e.after -and $now -cne $e.before) {
            throw ('Modified after installation; keeping local changes: ' + $e.path)
        }
        if ($null -ne $e.before -and (File-Sha (Checked-Child $backup ('original/' + $e.path))) -cne $e.before) {
            throw ('Damaged backup: ' + $e.path)
        }
    }
    foreach ($e in $journal.files) {
        $dst = Checked-Child $game $e.path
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
        }
        else {
            Install-Bytes (Checked-Child $backup ('original/' + $e.path)) $dst
        }
        if ((File-Sha $dst) -cne $e.before) {
            throw ('Rollback verification failed: ' + $e.path)
        }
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
