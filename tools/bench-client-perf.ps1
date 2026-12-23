# 【模块职责】在隔离目录调度 A/B 启动、采集进程状态和可见场景标记；不把日志当画面。
# 【上下游】使用正常启动器与 ClientPerfMetrics；输出分项时长与缺测状态。
# 【线程模型与不变量】保留隔离、回滚和现有 32 位地址空间边界；自测不启动原版游戏。
# 【修改指南】先运行 -SelfTest，再用独立样本与既有指标对照。
[CmdletBinding()]
param(
[string]$GameRoot,
[ValidateRange(1, 20)][int]$Pairs = 5,
[ValidateSet('balanced-144hz', 'ultra-144hz', 'low-latency-physx', 'flagship-144hz-rtx', `
    'esports-240hz-lowlatency', 'balanced-120hz-physx', 'handheld-60hz-eco', 'ultrabook-intel-cool-45fps', `
        'ultrabook-intel-60fps', 'desktop-gpu-balanced-144hz', 'desktop-gpu-max-144hz')][string]$Profile = `
            'balanced-144hz',
[ValidateRange(30, 900)][int]$TrialTimeoutSeconds = 240,
[ValidateRange(5, 120)][int]$VillageSampleSeconds = 15,
[string]$PresentMonExe,
[string]$Destination,
[string]$ServerLogPath,
[switch]$SelfTest
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'overlay-common.ps1')
$pin = '89c09408c06ae749b5a3cfa353d476869e3c870f6c71744cdabab2e5ad5b2cd9'
Import-Module (Join-Path $PSScriptRoot 'ClientPerfMetrics.psm1') -DisableNameChecking -Force -Scope Local

function Check-Pe32([string]$Binary) {
    if ((File-Sha $Binary) -cne $pin) {
        throw 'The game binary is not the pinned offline client build.'
    }
    $f = [IO.File]::OpenRead($Binary)
    $r = New-Object IO.BinaryReader($f)
    try {
        $f.Position = 60
        $offset = $r.ReadUInt32()
        $f.Position = $offset
        if ($r.ReadUInt32() -ne 17744 -or $r.ReadUInt16() -ne 332) {
            throw 'Expected x86 PE.'
        }
        $f.Position = $offset + 22
        $flags = $r.ReadUInt16()
        if ($r.ReadUInt16() -ne 267) {
            throw 'Expected PE32 optional header.'
        }
        return (($flags -band 32) -ne 0)
    } finally {
        $r.Dispose()
    }
}
function Game-ByPath([string]$Executable) {
    foreach ($p in @(Get-Process -Name 'JFZR' -ErrorAction SilentlyContinue)) {
        try {
            if ($p.Path -eq $Executable -and !$p.HasExited -and $p.Threads.Count -gt 0) {
                return $p
            }
        } catch { }
        $p.Dispose()
    }
    return $null
}
function Restore-Option([string]$Backup, [string]$Option, [bool]$HadOption) {
    if ($HadOption) {
        Install-Bytes $Backup $Option
    }
    elseif ([IO.File]::Exists($Option)) {
        [IO.File]::Delete($Option)
    }
}

# Only retain the reported process if it really runs our selected executable.
# Non-matching handles are released here. Run-Trial owns any matching handle.
function Resolve-TrialClient($FirstPid, [string]$Binary) {
    $candidate = Get-Process -Id $FirstPid -ErrorAction SilentlyContinue
    if ($null -ne $candidate) {
        try {
            if ($candidate.Path -eq $Binary) {
                return $candidate
            } else {
                $candidate.Dispose()
            }
        } catch {
            $candidate.Dispose()
        }
    }
    return $null
}

# All peak counters are bytes. A disappearing process must not mask a completed sample.
function Update-TrialPeak($Trial, $at, [long]$Limit) {
    if ($null -ne $Trial.game -and !$Trial.game.HasExited) {
        try {
            $Trial.game.Refresh()
            $Trial.peakVirtual = [Math]::Max($Trial.peakVirtual, $Trial.game.PeakVirtualMemorySize64)
            $Trial.peakPrivate = [Math]::Max($Trial.peakPrivate, $Trial.game.PrivateMemorySize64)
            $Trial.peakWorkingSet = [Math]::Max($Trial.peakWorkingSet, $Trial.game.PeakWorkingSet64)
        } catch [InvalidOperationException] { }
        if ($Trial.peakVirtual -ge ($Limit - 512MB) -and $null -eq $Trial.alert) {
            $Trial.alert = $at
            Write-Warning 'PE32 virtual-size peak is approaching the configured guard margin.'
        }
    }
}

function Wait-TrialExit($Trial, $clock, $trace, $Binary, $Limit, $local, $server, $frames, `
    $launcherProc, $name) {
    $closingAt = $null
    $deadline = $TrialTimeoutSeconds * 1000
    $captureStarted = $false
    while ($true) {
        $at = $clock.ElapsedMilliseconds
        $phase = Trace-Values $trace
        if ($null -eq $Trial.firstPid -and $phase.ContainsKey('client_started')) {
            $Trial.firstPid = $phase['client_started'].value
            $Trial.game = Resolve-TrialClient $Trial.firstPid $Binary
        }
        Update-TrialPeak $Trial $at $Limit
        if (!$Trial.events.ContainsKey('village_load_end') -or !$Trial.events.ContainsKey('stage_load_request')) {
            Read-Markers $local 'client_log_observed' $Trial.events $at
            Read-Markers $server 'server_log_observed' $Trial.events $at
        }
        if ($Trial.events.ContainsKey('village_load_end') -and !$captureStarted -and $PresentMonExe -and
            $null -ne $Trial.game -and !$Trial.game.HasExited) {
            $flagsMon = @('--process_id', ([string]$Trial.game.Id), '--output_file', ('"' + $frames + '"'),
                '--no_console_stats', '--terminate_on_proc_exit', '--timed', ([string]$VillageSampleSeconds),
                '--terminate_after_timed')
            $Trial.capture = Start-Process -FilePath $PresentMonExe -ArgumentList $flagsMon -PassThru
            $captureStarted = $true
        }
        if ($launcherProc.HasExited) {
            break
        }
        $villageDone = $Trial.events.ContainsKey('village_load_end') -and
        ($at - $Trial.events['village_load_end'].observed_ms -ge $VillageSampleSeconds * 1000)
        if (($villageDone -or $at -ge $deadline) -and $null -eq $closingAt) {
            $closingAt = $at
            if ($null -ne $Trial.game -and !$Trial.game.HasExited) {
                $null = $Trial.game.CloseMainWindow()
            }
            Write-Host "[$name] If the game is still open, close it normally to continue."
        }
        if ($null -ne $closingAt -and $at - $closingAt -ge 25000) {
            throw 'Client/launcher did not exit gracefully. No game or server was force-killed.'
        }
        Start-Sleep -Milliseconds 75
    }
}

function Format-TrialReport($Trial, $phase, $launcherProc, $Pair, $Label, $Limit, $local, $server, $frames) {
    $markerNames = @(Get-ClientPerfMarkerNames)
    $missed = @($markerNames | Where-Object {
        !$Trial.events.ContainsKey($_)
    })
    $clientOK = $launcherProc.ExitCode -eq 0 -and $phase.ContainsKey('client_exit') -and
    $phase.ContainsKey('window_visible') -and $phase.ContainsKey('launcher_start')
    $sceneOK = $clientOK -and !$missed.Count
    $toVillage = $null
    if ($sceneOK) {
        $v = @($markerNames | ForEach-Object {
            $Trial.events[$_].observed_ms
        })
        for ($i = 1; $i -lt $v.Count; $i++) {
            if ($v[$i] -lt $v[$i - 1]) {
                $sceneOK = $false
            }
        }
        if ($sceneOK -and $v[4] -gt $v[2]) {
            $toVillage = $v[4] - $v[2]
        }
    }
    $windowMs = $null
    if ($clientOK) {
        $windowMs = $phase['window_visible'].ms - $phase['launcher_start'].ms
    }
    return [ordered]@{
        pair = $Pair
        cohort = $Label
        launcher_exit = $launcherProc.ExitCode
        desktop_refresh_hz = $(if ($phase.ContainsKey('desktop_refresh_hz')) {
            $phase['desktop_refresh_hz'].value
        } else {
            $null
        })
        window_visible_ms = $windowMs
        join_village_to_end_ms = $toVillage
        scene_markers_complete_and_ordered = $sceneOK
        unobserved_markers = $missed
        first_log_observations = $Trial.events
        launcher_clock_phases = $phase
        peak_virtual_bytes = $Trial.peakVirtual
        sampled_peak_private_bytes = $Trial.peakPrivate
        peak_working_set_bytes = $Trial.peakWorkingSet
        estimated_virtual_headroom_bytes = $(if ($Trial.peakVirtual -gt 0) {
            $Limit - $Trial.peakVirtual
        } else {
            $null
        })
        memory_guard_warned = ($null -ne $Trial.alert)
        log_read_limit_or_rotation = ($local.capped -or $server.capped)
        transient_log_read_retries = ($local.read_retries + $server.read_retries)
        presentmon = (Frame-Summary $frames)
    }
}

function Run-Trial([string]$Label, [int]$Pair, [string]$HomeDir, [string]$Launcher, [string]$Binary, `
    [long]$Limit) {
    $name = ('pair{0:d2}-{1}' -f $Pair, $Label)
    $trace = Join-Path $Destination ($name + '.launcher.csv')
    $id = [Guid]::NewGuid().ToString('N')
    $logName = 'Client.p4-' + $id + '.log'
    $local = New-Reader (Join-Path $HomeDir $logName)
    $serverOffset = 0L
    if ($ServerLogPath -and [IO.File]::Exists($ServerLogPath)) {
        $serverOffset = (Get-Item -LiteralPath $ServerLogPath).Length
    }
    $server = New-Reader $ServerLogPath $serverOffset
    $frames = Join-Path $Destination ($name + '.presentmon.csv')
    $flags = @('--profile', 'baseline', '--perf-trace', ('"' + $trace + '"'), '--diagnostic-log', $logName)
    if ($Label -eq 'tuned') {
        $flags[1] = $Profile
        if ($Profile -in @('balanced-144hz', 'ultra-144hz', 'low-latency-physx')) {
            $flags += @('--fast-overlay')
        }
    }
    $active = Game-ByPath $Binary
    if ($null -ne $active) {
        $active.Dispose()
        throw 'Close the game before each paired trial.'
    }

    Write-Host ("[$name] Use the same character, then enter the same village; leave the window in foreground.")
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $launcherProc = Start-Process -FilePath $Launcher -ArgumentList $flags -WorkingDirectory $HomeDir -PassThru
    $Trial = @{
        capture = $null
        game = $null
        firstPid = $null
        events = @{}
        alert = $null
        peakVirtual = 0L
        peakPrivate = 0L
        peakWorkingSet = 0L
    }
    try {
        Wait-TrialExit $Trial $clock $trace $Binary $Limit $local $server $frames $launcherProc $name
        Read-Markers $local 'client_log_observed' $Trial.events $clock.ElapsedMilliseconds
        Read-Markers $server 'server_log_observed' $Trial.events $clock.ElapsedMilliseconds
        if ($null -ne $Trial.capture) {
            $null = $Trial.capture.WaitForExit(4000)
        }
        $phase = Trace-Values $trace
        return Format-TrialReport $Trial $phase $launcherProc $Pair $Label $Limit $local $server $frames
    } finally {
        if ($null -ne $Trial.game) {
            $Trial.game.Dispose()
        }
        if ($null -ne $Trial.capture) {
            try {
                if (!$Trial.capture.HasExited) {
                    $Trial.capture.Kill()
                    $null = $Trial.capture.WaitForExit(4000)
                }
            } finally {
                $Trial.capture.Dispose()
            }
        }
        $launcherProc.Dispose()
    }
}

if ($SelfTest) {
    $dir = Join-Path ([IO.Path]::GetTempPath()) ('kritika-p4-bench-test-' + [Guid]::NewGuid().ToString('N'))
    $null = [IO.Directory]::CreateDirectory($dir)
    try {
        $nl = [Environment]::NewLine
        $log = Join-Path $dir 'local.log'
        [IO.File]::WriteAllText($log, "WorldStatusService Connected", [Text.Encoding]::Unicode)
        $r = New-Reader $log
        $e = @{}
        Read-Markers $r 'fixture' $e 40
        if ($e.Count) {
            throw 'Unterminated line was consumed.'
        }
        $lines = @('', '[Client] LogOn Request. fixture', 'JoinVillage', 'StageLoadRequest', `
            'village load end.', '')
        [IO.File]::AppendAllText($log, ($lines -join $nl), [Text.Encoding]::Unicode)
        Read-Markers $r 'fixture' $e 90
        if ($e.Count -ne 5 -or $e['village_load_end'].observed_ms -ne 90) {
            throw 'Synthetic UTF16 marker detection failed.'
        }
        Test-ClientFrameMetrics $dir
        $trace = Join-Path $dir 'trace.csv'
        [IO.File]::WriteAllLines($trace, [string[]]@('0,launcher_start,0', '5,client_started,123', `
            '20,window_visible,0'))
        if ((Trace-Values $trace)['window_visible'].ms -ne 20) {
            throw 'Launcher trace parser failed.'
        }
        Write-Output 'PASS: synthetic UTF-16 partial-line events, launcher clock, frame percentiles and 1% low.'
    } finally {
        [IO.Directory]::Delete($dir, $true)
    }
    exit 0
}

if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    throw 'Real A/B requires Windows. Only -SelfTest is supported here.'
}
if (!$GameRoot) {
    throw 'Supply -GameRoot for the existing offline game installation.'
}
$gameRoot = Resolve-OverlayRoot $GameRoot
$homeDir = Checked-Child $gameRoot 'kritika_test'
$binary = Checked-Child $homeDir 'JFZR.exe'
$launcher = Checked-Child $homeDir 'KritikaLauncher.exe'
if (![IO.File]::Exists($launcher)) {
    throw 'First compile KritikaLauncher.exe with the installed build-native-launcher.ps1.'
}
$config = Read-SafeXml (Checked-Child $homeDir 'systemconfig.xml')
foreach ($xp in @('/config/gateway/ip', '/config/publisher_tencent/serverip')) {
    $items = $config.SelectNodes($xp)
    if ($items.Count -ne 1 -or $items[0].GetAttribute('value') -ne '127.0.0.1') {
        throw 'Bench only supports the pinned loopback installation.'
    }
}
$laa = Check-Pe32 $binary
$limit = 2GB
if ($laa -and [Environment]::Is64BitOperatingSystem) {
    $limit = 4GB
}
if ($Profile -in @('balanced-144hz', 'ultra-144hz', 'low-latency-physx') -and !(Test-Path -LiteralPath `
    (Join-Path $homeDir 'fast_overlay_p4/fast_overlay.files.sha256') -PathType Leaf)) {
    throw 'Build the separate fast_overlay_p4 first. A/B requires a verified tuned overlay.'
}
if ($PresentMonExe) {
    $PresentMonExe = [IO.Path]::GetFullPath($PresentMonExe)
    if (![IO.File]::Exists($PresentMonExe)) {
        throw 'Supply an installed official PresentMon console executable.'
    }
}
if ($ServerLogPath) {
    $ServerLogPath = [IO.Path]::GetFullPath($ServerLogPath)
}
if (!$Destination) {
    $Destination = Join-Path $gameRoot ('p4-bench-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
}
$Destination = [IO.Path]::GetFullPath($Destination)
if (Test-Path -LiteralPath $Destination) {
    throw 'Use a new -Destination to preserve prior evidence.'
}
$null = [IO.Directory]::CreateDirectory($Destination)
$option = Checked-Child $homeDir 'option.xml'
$active = Game-ByPath $binary
if ($null -ne $active) {
    $active.Dispose()
    throw 'Close the running client first.'
}
$working = Join-Path ([IO.Path]::GetTempPath()) ('kritika-p4-original-option-' + [Guid]::NewGuid().ToString('N'))
$null = [IO.Directory]::CreateDirectory($working)
$backup = Join-Path $working 'option.xml'
$had = [IO.File]::Exists($option)
if ($had) {
    [IO.File]::Copy($option, $backup, $false)
}
$results = @()
try {
    for ($i = 1;$i -le $Pairs;$i++) {
        $order = @('base', 'tuned')
        if ($i % 2 -eq 0) {
            $order = @('tuned', 'base')
        }
        foreach ($cohort in $order) {
            Restore-Option $backup $option $had
            $results += Run-Trial $cohort $i $homeDir $launcher $binary $limit
            [IO.File]::WriteAllText((Join-Path $Destination 'trials.json'),
            (ConvertTo-Json -InputObject $results -Depth 12), [Text.Encoding]::UTF8)
        }
    }
} finally {
    $active = Game-ByPath $binary
    if ($null -eq $active) {
        Restore-Option $backup $option $had
        [IO.Directory]::Delete($working, $true)
    } else {
        $active.Dispose()
        Write-Warning ("Game remains active. The original option.xml backup stays local at: " + $working)
    }
}
$rows = @()
foreach ($cohort in @('base', 'tuned')) {
    $set = @($results | Where-Object {
        $_.cohort -eq $cohort
    })
    $win = @($set | Where-Object {
        $null -ne $_.window_visible_ms
    } | ForEach-Object {
        $_.window_visible_ms
    })
    $town = @($set | Where-Object {
        $null -ne $_.join_village_to_end_ms
    } | ForEach-Object {
        $_.join_village_to_end_ms
    })
    $rows += [ordered]@{
        cohort = $cohort
        trials = $set.Count
        successful_windows = $win.Count
        startup_p50_ms = (Percentile $win 0.50)
        startup_p95_ms = (Percentile $win 0.95)
        complete_ordered_village = $town.Count
        village_p50_ms = (Percentile $town 0.50)
        village_p95_ms = (Percentile $town 0.95)
    }
}
$report = [ordered]@{
    schema = 1
    client_sha256 = $pin
    client_laa = $laa
    virtual_address_theoretical_bytes = $limit
    instrumentation = ('75 ms polling target; game/server log event values are first ' + `
        'observations, not packet capture')
    cache_policy = 'natural Windows caching; baseline/tuned alternates AB then BA; OS file cache never flushed'
    profile = $Profile
    pairs = $Pairs
    summary = $rows
    trials = $results
}
[IO.File]::WriteAllText((Join-Path $Destination 'bench-client-perf.json'),
($report | ConvertTo-Json -Depth 12), [Text.Encoding]::UTF8)
$md = @('# Kritika local A/B', '',
'Times are in ms; missing milestones are not replaced by zeros. This is a local diagnostic run.',
'',
'| Cohort | Trials | Window samples | Startup p50/p95 | Village samples | Village p50/p95 |',
'|---|---:|---:|---:|---:|---:|')
foreach ($row in $rows) {
    $md += ('| {0} | {1} | {2} | {3}/{4} | {5} | {6}/{7} |' -f $row.cohort, $row.trials, $row.successful_windows,
    $row.startup_p50_ms, $row.startup_p95_ms, $row.complete_ordered_village, $row.village_p50_ms, `
        $row.village_p95_ms)
}
$md += @('', ('Per-trial diagnostic stage values, memory headroom and optional ' + `
    'PresentMon frame stats are in the JSON.'))
[IO.File]::WriteAllLines((Join-Path $Destination 'bench-client-perf.md'), $md, [Text.Encoding]::UTF8)
Write-Output 'Local reports written. Review incomplete trials and thin frame samples before comparing modes.'
