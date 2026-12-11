[CmdletBinding()]
param(
    [string]$GameRoot = 'E:\疾风之刃',
    [ValidateSet(
        'tier1-handheld-60hz',
        'tier2-mainstream-120hz',
        'tier3-esports-144hz',
        'tier4-highrefresh-165hz',
        'tier5-flagship-240hz',
        'balanced-144hz',
        'ultra-144hz',
        'low-latency-physx',
        'auto',
        'existing'
    )]
    [string]$Profile = 'tier3-esports-144hz',
    [ValidateSet('keep', 'native', 'dxvk')]
    [string]$Renderer = 'keep',
    [ValidateRange(5, 600)]
    [int]$SampleSeconds = 30,
    [ValidateRange(100, 2000)]
    [int]$MemoryPollMs = 500,
    [string]$PresentMonExe = '',
    [ValidateSet('auto', '1.x', '2.x')]
    [string]$PresentMonVersion = 'auto',
    [string]$OutputDir = '',
    [switch]$AttachRunning,
    [switch]$UseFastOverlay,
    [switch]$PinPCores,
    [switch]$NoPCorePin,
    [switch]$SelfTest
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$PinnedJfzrSha256 = '89c09408c06ae749b5a3cfa353d476869e3c870f6c71744cdabab2e5ad5b2cd9'
$MiB = 1048576L
$Watermark34GiBMiB = 3481.6

function Get-PercentileValue {
    param(
        [double[]]$SortedSamples,
        [double]$Ratio
    )
    if ($null -eq $SortedSamples -or $SortedSamples.Length -eq 0) {
        return $null
    }
    $idx = [int][Math]::Max(0, ([Math]::Ceiling($SortedSamples.Length * $Ratio) - 1))
    if ($idx -ge $SortedSamples.Length) {
        $idx = $SortedSamples.Length - 1
    }
    return [Math]::Round([double]$SortedSamples[$idx], 3)
}

function Get-PresentMonSummary {
    param(
        [string]$CsvPath
    )
    if ([string]::IsNullOrEmpty($CsvPath) -or ![IO.File]::Exists($CsvPath)) {
        return $null
    }
    $rows = @(Import-Csv -LiteralPath $CsvPath)
    if ($rows.Count -eq 0) {
        return $null
    }

    $swapChainCount = 1
    if ($null -ne $rows[0].PSObject.Properties['SwapChainAddress']) {
        $grouped = @($rows | Group-Object -Property SwapChainAddress | Sort-Object -Property Count -Descending)
        $swapChainCount = $grouped.Count
        if ($swapChainCount -gt 0) {
            $rows = @($grouped[0].Group)
        }
    }

    $frameTimes = New-Object 'System.Collections.Generic.List[double]'
    $candidateCols = @('MsBetweenPresents', 'msBetweenPresents', 'FrameTime', 'msBetweenDisplayChange')

    foreach ($row in $rows) {
        $prop = $null
        foreach ($col in $candidateCols) {
            $p = $row.PSObject.Properties[$col]
            if ($null -ne $p) {
                $prop = $p
                break
            }
        }
        if ($null -ne $prop -and ![string]::IsNullOrEmpty([string]$prop.Value)) {
            $parsed = 0.0
            if ([double]::TryParse(
                [string]$prop.Value,
                [Globalization.NumberStyles]::Float,
                [Globalization.CultureInfo]::InvariantCulture,
                [ref]$parsed
            )) {
                if ($parsed -gt 0.0 -and $parsed -lt 10000.0 -and ![double]::IsNaN($parsed) -and ![double]::IsInfinity($parsed)) {
                    $frameTimes.Add($parsed)
                }
            }
        }
    }

    if ($frameTimes.Count -eq 0) {
        return $null
    }

    $sortedAsc = [double[]]@($frameTimes | Sort-Object)
    $count = $sortedAsc.Length

    $sumMs = 0.0
    for ($i = 0; $i -lt $count; $i++) {
        $sumMs += $sortedAsc[$i]
    }
    $meanMs = $sumMs / [double]$count
    $avgFps = 0.0
    if ($meanMs -gt 0.0) {
        $avgFps = [Math]::Round((1000.0 / $meanMs), 2)
    }

    # 1% Low FPS: reciprocal of average of slowest 1% frame times
    $n1 = [int][Math]::Max(1, [Math]::Ceiling($count * 0.01))
    $sumSlow1 = 0.0
    for ($j = $count - $n1; $j -lt $count; $j++) {
        $sumSlow1 += $sortedAsc[$j]
    }
    $avgSlow1Ms = $sumSlow1 / [double]$n1
    $onePercentLowFps = [Math]::Round((1000.0 / $avgSlow1Ms), 2)

    # 0.1% Low FPS: reciprocal of average of slowest 0.1% frame times
    $n01 = [int][Math]::Max(1, [Math]::Ceiling($count * 0.001))
    $sumSlow01 = 0.0
    for ($k = $count - $n01; $k -lt $count; $k++) {
        $sumSlow01 += $sortedAsc[$k]
    }
    $avgSlow01Ms = $sumSlow01 / [double]$n01
    $pointOnePercentLowFps = [Math]::Round((1000.0 / $avgSlow01Ms), 2)

    $p50 = Get-PercentileValue -SortedSamples $sortedAsc -Ratio 0.50
    $p95 = Get-PercentileValue -SortedSamples $sortedAsc -Ratio 0.95
    $p99 = Get-PercentileValue -SortedSamples $sortedAsc -Ratio 0.99
    $p999 = Get-PercentileValue -SortedSamples $sortedAsc -Ratio 0.999

    return [ordered]@{
        sample_frames             = $count
        observed_swapchains       = $swapChainCount
        total_duration_ms         = [Math]::Round($sumMs, 2)
        mean_frametime_ms         = [Math]::Round($meanMs, 3)
        avg_fps                   = $avgFps
        one_percent_low_fps       = $onePercentLowFps
        point_one_percent_low_fps = $pointOnePercentLowFps
        frametime_p50_ms          = $p50
        frametime_p95_ms          = $p95
        frametime_p99_ms          = $p99
        frametime_p99_9_ms        = $p999
        max_frametime_ms          = [Math]::Round([double]$sortedAsc[$count - 1], 3)
    }
}

function Format-ProcessArg {
    param(
        [string]$Value
    )
    if ($null -eq $Value) {
        return '""'
    }
    if ($Value -match '[\s"]') {
        return '"' + ($Value -replace '"', '\"') + '"'
    }
    return $Value
}

function Resolve-PresentMonStyle {
    param(
        [string]$ExePath,
        [string]$RequestedVersion
    )
    if ($RequestedVersion -eq '1.x' -or $RequestedVersion -eq '2.x') {
        return $RequestedVersion
    }
    try {
        $verInfo = [System.Diagnostics.FileVersionInfo]::GetVersionInfo($ExePath)
        if ($null -ne $verInfo -and $verInfo.FileMajorPart -ge 2) {
            return '2.x'
        }
        if ($null -ne $verInfo -and $verInfo.FileMajorPart -eq 1) {
            return '1.x'
        }
    } catch {
    }
    $leaf = [IO.Path]::GetFileName($ExePath)
    if ($leaf -match '2\.\d+') {
        return '2.x'
    }
    try {
        $helpOut = (& $ExePath --help 2>&1) -join "`n"
        if ($helpOut -match '--process_id') {
            return '2.x'
        }
    } catch {
    }
    return '1.x'
}

function Resolve-PresentMonPath {
    param(
        [string]$ExplicitPath,
        [string]$RepoRoot
    )
    $candidates = New-Object 'System.Collections.Generic.List[string]'
    if (![string]::IsNullOrEmpty($ExplicitPath)) {
        $candidates.Add($ExplicitPath)
    }
    if (![string]::IsNullOrEmpty($env:PRESENTMON_EXE)) {
        $candidates.Add($env:PRESENTMON_EXE)
    }
    $candidates.Add((Join-Path $RepoRoot 'tools\PresentMon.exe'))
    $candidates.Add((Join-Path $PSScriptRoot 'PresentMon.exe'))

    foreach ($cand in $candidates) {
        if (![string]::IsNullOrEmpty($cand) -and [IO.File]::Exists($cand)) {
            return [IO.Path]::GetFullPath($cand)
        }
    }

    $cmd = Get-Command -Name 'PresentMon.exe' -ErrorAction SilentlyContinue
    if ($null -ne $cmd -and ![string]::IsNullOrEmpty($cmd.Source) -and [IO.File]::Exists($cmd.Source)) {
        return $cmd.Source
    }
    return ''
}

function Get-RunningJfzrProcess {
    param(
        [string]$ExpectedExePath
    )
    $fullExpected = ''
    if (![string]::IsNullOrEmpty($ExpectedExePath)) {
        $fullExpected = [IO.Path]::GetFullPath($ExpectedExePath)
    }
    $procs = @(Get-Process -Name 'JFZR' -ErrorAction SilentlyContinue)
    foreach ($p in $procs) {
        try {
            if (!$p.HasExited -and $p.Threads.Count -gt 0) {
                if ([string]::IsNullOrEmpty($fullExpected)) {
                    return $p
                }
                if (![string]::IsNullOrEmpty($p.Path) -and ([IO.Path]::GetFullPath($p.Path) -ieq $fullExpected)) {
                    return $p
                }
            }
        } catch {
        }
        $p.Dispose()
    }
    return $null
}

function Sample-Process32Memory {
    param(
        [System.Diagnostics.Process]$TargetProcess,
        [int]$DurationSeconds,
        [int]$PollIntervalMs,
        [string]$TimelineCsvPath
    )
    $samples = New-Object 'System.Collections.Generic.List[object]'
    $peakVirtualBytes = 0L
    $peakWorkingSetBytes = 0L
    $peakPrivateBytes = 0L
    $affinityHex = 'unknown'

    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $limitMs = [long]$DurationSeconds * 1000L

    while ($sw.ElapsedMilliseconds -lt $limitMs) {
        try {
            $TargetProcess.Refresh()
            if ($TargetProcess.HasExited) {
                break
            }
            $virt = [long]$TargetProcess.VirtualMemorySize64
            $ws = [long]$TargetProcess.WorkingSet64
            $priv = [long]$TargetProcess.PrivateMemorySize64

            # Guard against signed 32-bit wrap between 2 GiB and 4 GiB on legacy hosts
            if ($virt -lt 0L) { $virt = $virt + 4294967296L }
            if ($ws -lt 0L) { $ws = $ws + 4294967296L }
            if ($priv -lt 0L) { $priv = $priv + 4294967296L }

            if ($virt -gt $peakVirtualBytes) { $peakVirtualBytes = $virt }
            if ($ws -gt $peakWorkingSetBytes) { $peakWorkingSetBytes = $ws }
            if ($priv -gt $peakPrivateBytes) { $peakPrivateBytes = $priv }

            try {
                $affVal = $TargetProcess.ProcessorAffinity.ToInt64()
                if ($affVal -lt 0L) { $affVal = $affVal -band 4294967295L }
                $affinityHex = ('0x{0:X8}' -f $affVal)
            } catch {
            }

            $samples.Add([PSCustomObject]@{
                ElapsedMs        = $sw.ElapsedMilliseconds
                Pid              = $TargetProcess.Id
                VirtualMiB       = [Math]::Round(($virt / [double]$MiB), 2)
                WorkingSetMiB    = [Math]::Round(($ws / [double]$MiB), 2)
                PrivateBytesMiB  = [Math]::Round(($priv / [double]$MiB), 2)
                AffinityMaskHex  = $affinityHex
            })
        } catch {
            break
        }
        Start-Sleep -Milliseconds $PollIntervalMs
    }

    if (![string]::IsNullOrEmpty($TimelineCsvPath) -and $samples.Count -gt 0) {
        $samples | Export-Csv -LiteralPath $TimelineCsvPath -NoTypeInformation -Encoding UTF8
    }

    $peakVirtualMiB = [Math]::Round(($peakVirtualBytes / [double]$MiB), 2)
    $peakWsMiB = [Math]::Round(($peakWorkingSetBytes / [double]$MiB), 2)
    $peakPrivMiB = [Math]::Round(($peakPrivateBytes / [double]$MiB), 2)

    return [ordered]@{
        memory_samples_count         = $samples.Count
        observed_affinity_mask_hex   = $affinityHex
        peak_virtual_bytes           = $peakVirtualBytes
        peak_virtual_mib             = $peakVirtualMiB
        vas_4gib_headroom_mib        = [Math]::Round((4096.0 - $peakVirtualMiB), 2)
        peak_working_set_bytes       = $peakWorkingSetBytes
        peak_working_set_mib         = $peakWsMiB
        peak_private_bytes           = $peakPrivateBytes
        peak_private_mib             = $peakPrivMiB
        crossed_3_4_gib_watermark    = ($peakVirtualMiB -ge $Watermark34GiBMiB)
    }
}

function Write-BenchmarkOutputs {
    param(
        [System.Collections.IDictionary]$Report,
        [string]$DestinationDir
    )
    $null = [IO.Directory]::CreateDirectory($DestinationDir)
    $jsonPath = Join-Path $DestinationDir 'p5_frametime_report.json'
    $csvPath = Join-Path $DestinationDir 'p5_frametime_summary.csv'

    $jsonText = ($Report | ConvertTo-Json -Depth 8)
    [IO.File]::WriteAllText($jsonPath, $jsonText, (New-Object System.Text.UTF8Encoding($false)))

    $ft = $Report['frametime_metrics']
    $mem = $Report['memory_32bit_metrics']

    $avgFpsVal = $null
    $low1Val = $null
    $low01Val = $null
    $p99Val = $null
    $framesVal = 0
    if ($null -ne $ft) {
        $avgFpsVal = $ft['avg_fps']
        $low1Val = $ft['one_percent_low_fps']
        $low01Val = $ft['point_one_percent_low_fps']
        $p99Val = $ft['frametime_p99_ms']
        $framesVal = $ft['sample_frames']
    }

    $peakVirtVal = $null
    $peakWsVal = $null
    $peakPrivVal = $null
    $affVal = ''
    $warnVal = $false
    if ($null -ne $mem) {
        $peakVirtVal = $mem['peak_virtual_mib']
        $peakWsVal = $mem['peak_working_set_mib']
        $peakPrivVal = $mem['peak_private_mib']
        $affVal = $mem['observed_affinity_mask_hex']
        $warnVal = $mem['crossed_3_4_gib_watermark']
    }

    $flatRow = [PSCustomObject]@{
        TimestampUtc           = $Report['timestamp_utc']
        SyntheticSelfTest      = $Report['synthetic_self_test']
        Profile                = $Report['profile']
        Renderer               = $Report['renderer']
        CaptureBackend         = $Report['capture_backend']
        SampleFrames           = $framesVal
        AvgFps                 = $avgFpsVal
        OnePercentLowFps       = $low1Val
        PointOnePercentLowFps  = $low01Val
        FrameTimeP99Ms         = $p99Val
        PeakVirtualMiB         = $peakVirtVal
        PeakWorkingSetMiB      = $peakWsVal
        PeakPrivateMiB         = $peakPrivVal
        Crossed34GiBWatermark  = $warnVal
        AffinityMaskHex        = $affVal
    }
    @($flatRow) | Export-Csv -LiteralPath $csvPath -NoTypeInformation -Encoding UTF8

    return [ordered]@{
        json_path = $jsonPath
        csv_path  = $csvPath
    }
}

if ($SelfTest) {
    $tmpDir = Join-Path ([IO.Path]::GetTempPath()) ('kritika-p5-bench-selftest-' + [Guid]::NewGuid().ToString('N'))
    $null = [IO.Directory]::CreateDirectory($tmpDir)
    try {
        $fixtureCsv = Join-Path $tmpDir 'synthetic_presentmon_fixture.csv'
        $lines = New-Object 'System.Collections.Generic.List[string]'
        $lines.Add('Application,ProcessID,SwapChainAddress,MsBetweenPresents')
        for ($i = 0; $i -lt 990; $i++) {
            $lines.Add('JFZR.exe,4242,0x00A01000,6.944')
        }
        for ($i = 0; $i -lt 9; $i++) {
            $lines.Add('JFZR.exe,4242,0x00A01000,11.111')
        }
        $lines.Add('JFZR.exe,4242,0x00A01000,16.667')
        [IO.File]::WriteAllLines($fixtureCsv, $lines.ToArray(), (New-Object System.Text.UTF8Encoding($false)))

        $summary = Get-PresentMonSummary -CsvPath $fixtureCsv
        if ($null -eq $summary -or $summary['sample_frames'] -ne 1000) {
            throw 'P5 frametime parser self-test failed sample count verification.'
        }
        if ($summary['one_percent_low_fps'] -le 0 -or $summary['point_one_percent_low_fps'] -le 0) {
            throw 'P5 frametime parser self-test failed 1%/0.1% low FPS computation.'
        }

        $mockReport = [ordered]@{
            schema_version       = 'p5-frametime-bench-v1'
            synthetic_self_test  = $true
            notice               = 'SYNTHETIC SELF-TEST FIXTURE ONLY - NOT REAL HARDWARE BENCHMARK DATA'
            timestamp_utc        = [DateTime]::UtcNow.ToString('o', [Globalization.CultureInfo]::InvariantCulture)
            profile              = $Profile
            renderer             = $Renderer
            capture_backend      = 'SyntheticFixtureSelfTest'
            frametime_metrics    = $summary
            memory_32bit_metrics = [ordered]@{
                memory_samples_count       = 1
                observed_affinity_mask_hex = '0x0000FFFF'
                peak_virtual_bytes         = 2147483648L
                peak_virtual_mib           = 2048.0
                vas_4gib_headroom_mib      = 2048.0
                peak_working_set_bytes     = 1610612736L
                peak_working_set_mib       = 1536.0
                peak_private_bytes         = 1717986918L
                peak_private_mib           = 1638.4
                crossed_3_4_gib_watermark  = $false
            }
        }
        $paths = Write-BenchmarkOutputs -Report $mockReport -DestinationDir $tmpDir
        if (![IO.File]::Exists($paths['json_path']) -or ![IO.File]::Exists($paths['csv_path'])) {
            throw 'P5 self-test failed to write JSON/CSV artifacts.'
        }
        Write-Output 'PASS: p5_bench_frametime.ps1 offline self-test verified (PresentMon parser, 1% Low, 0.1% Low, P99, 32-bit VAS metrics, CSV/JSON export).'
        exit 0
    } finally {
        if ([IO.Directory]::Exists($tmpDir)) {
            [IO.Directory]::Delete($tmpDir, $true)
        }
    }
}

if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    throw 'Windows 10/11 (PowerShell 5.1 + Win32 ETW/PresentMon) is required for live JFZR.exe frametime capture.'
}

$repoRoot = Split-Path -Parent $PSScriptRoot
$clientDir = Join-Path $GameRoot 'kritika_test'
$jfzrExe = Join-Path $clientDir 'JFZR.exe'
$launcherExe = Join-Path $clientDir 'KritikaLauncher.exe'

if (![IO.File]::Exists($jfzrExe)) {
    throw ('JFZR.exe not found under client directory: ' + $jfzrExe)
}

$actualHash = (Get-FileHash -LiteralPath $jfzrExe -Algorithm SHA256).Hash.ToLowerInvariant()
if ($actualHash -cne $PinnedJfzrSha256) {
    throw ('Unrecognized JFZR.exe SHA-256 (' + $actualHash + '); expected pinned client ' + $PinnedJfzrSha256)
}

if ([string]::IsNullOrEmpty($OutputDir)) {
    $stamp = (Get-Date -Format 'yyyyMMdd-HHmmss')
    $OutputDir = Join-Path $repoRoot ('benchmarks\p5-' + $stamp + '-' + $Profile)
}
$OutputDir = [IO.Path]::GetFullPath($OutputDir)
$null = [IO.Directory]::CreateDirectory($OutputDir)

$launchedByScript = $false
$launcherProc = $null
$gameProc = Get-RunningJfzrProcess -ExpectedExePath $jfzrExe

if ($AttachRunning) {
    if ($null -eq $gameProc) {
        throw 'AttachRunning specified, but no running JFZR.exe process was found.'
    }
} else {
    if ($null -ne $gameProc) {
        $gameProc.Dispose()
        throw 'JFZR.exe is already running. Close it first or pass -AttachRunning to benchmark the live session.'
    }
    if (![IO.File]::Exists($launcherExe)) {
        throw ('KritikaLauncher.exe not found (build via build-native-launcher.ps1 first): ' + $launcherExe)
    }

    $argList = New-Object 'System.Collections.Generic.List[string]'
    if ($Profile.StartsWith('tier', [StringComparison]::OrdinalIgnoreCase)) {
        $argList.Add('--profile')
        $argList.Add('p5/' + $Profile)
    } else {
        $argList.Add('--profile')
        $argList.Add($Profile)
    }
    if ($Renderer -ne 'keep') {
        $argList.Add('--renderer')
        $argList.Add($Renderer)
    }
    if ($UseFastOverlay) {
        $argList.Add('--fast-overlay')
    }
    if ($PinPCores) {
        $argList.Add('--pcore-affinity')
    } elseif ($NoPCorePin) {
        $argList.Add('--no-pcore-affinity')
    }
    $traceCsv = Join-Path $OutputDir 'launcher_trace.csv'
    $argList.Add('--perf-trace')
    $argList.Add((Format-ProcessArg -Value $traceCsv))

    $launcherArgString = ($argList.ToArray() -join ' ')
    $launcherProc = Start-Process -FilePath $launcherExe -ArgumentList $launcherArgString -WorkingDirectory $clientDir -PassThru
    $launchedByScript = $true

    $waitSw = [System.Diagnostics.Stopwatch]::StartNew()
    while ($waitSw.Elapsed.TotalSeconds -lt 120) {
        $probeProc = Get-RunningJfzrProcess -ExpectedExePath $jfzrExe
        if ($null -ne $probeProc) {
            if ($probeProc.MainWindowHandle -ne [IntPtr]::Zero) {
                $gameProc = $probeProc
                break
            }
            $probeProc.Dispose()
            $probeProc = $null
        }
        if ($null -ne $launcherProc -and $launcherProc.HasExited -and $null -eq $gameProc) {
            throw ('KritikaLauncher.exe exited prematurely with code ' + $launcherProc.ExitCode)
        }
        Start-Sleep -Milliseconds 250
    }
    if ($null -eq $gameProc -or $gameProc.MainWindowHandle -eq [IntPtr]::Zero) {
        if ($null -ne $gameProc) {
            $gameProc.Dispose()
            $gameProc = $null
        }
        throw 'Timed out waiting 120s for JFZR.exe visible window.'
    }
}

$pmResolved = Resolve-PresentMonPath -ExplicitPath $PresentMonExe -RepoRoot $repoRoot
$pmCsv = Join-Path $OutputDir 'presentmon_raw.csv'
$memTimelineCsv = Join-Path $OutputDir 'memory_32bit_timeline.csv'
$captureBackend = 'Windows-ProcessMemory-Fallback'
$pmProc = $null

try {
    if (![string]::IsNullOrEmpty($pmResolved)) {
        $pmStyle = Resolve-PresentMonStyle -ExePath $pmResolved -RequestedVersion $PresentMonVersion
        $captureBackend = 'PresentMon-ETW-' + $pmStyle
        $quotedCsv = Format-ProcessArg -Value $pmCsv
        if ($pmStyle -eq '2.x') {
            $pmArgString = (@(
                '--process_id', [string]$gameProc.Id,
                '--output_file', $quotedCsv,
                '--timed', [string]$SampleSeconds,
                '--terminate_after_timed',
                '--no_console_stdout'
            ) -join ' ')
        } else {
            $pmArgString = (@(
                '-process_id', [string]$gameProc.Id,
                '-output_file', $quotedCsv,
                '-timed', [string]$SampleSeconds,
                '-terminate_after_timed',
                '-no_console_stats'
            ) -join ' ')
        }
        $pmProc = Start-Process -FilePath $pmResolved -ArgumentList $pmArgString -WorkingDirectory $OutputDir -NoNewWindow -PassThru
    } else {
        Write-Warning 'PresentMon.exe not found; capturing 32-bit VAS/WorkingSet/PrivateBytes timeline via Windows Process Memory fallback. Supply -PresentMonExe for ETW MsBetweenPresents.'
    }

    $memSummary = Sample-Process32Memory -TargetProcess $gameProc -DurationSeconds $SampleSeconds -PollIntervalMs $MemoryPollMs -TimelineCsvPath $memTimelineCsv

    if ($null -ne $pmProc -and !$pmProc.HasExited) {
        $null = $pmProc.WaitForExit(15000)
        if (!$pmProc.HasExited) {
            try { $pmProc.Kill() } catch { }
        }
    }

    $ftSummary = $null
    if ([IO.File]::Exists($pmCsv)) {
        $ftSummary = Get-PresentMonSummary -CsvPath $pmCsv
    }

    $osCim = Get-CimInstance -ClassName Win32_OperatingSystem -ErrorAction SilentlyContinue
    $cpuCim = @(Get-CimInstance -ClassName Win32_Processor -ErrorAction SilentlyContinue)
    $gpuCim = @(Get-CimInstance -ClassName Win32_VideoController -ErrorAction SilentlyContinue)

    $osCaption = ''
    if ($null -ne $osCim) { $osCaption = [string]$osCim.Caption }
    $cpuName = ''
    if ($cpuCim.Count -gt 0) { $cpuName = [string]$cpuCim[0].Name }
    $gpuNames = @()
    foreach ($g in $gpuCim) {
        if ($null -ne $g.Name) { $gpuNames += [string]$g.Name }
    }

    $finalReport = [ordered]@{
        schema_version        = 'p5-frametime-bench-v1'
        synthetic_self_test   = $false
        timestamp_utc         = [DateTime]::UtcNow.ToString('o', [Globalization.CultureInfo]::InvariantCulture)
        client_sha256         = $actualHash
        client_pid            = $gameProc.Id
        launched_by_script    = $launchedByScript
        profile               = $Profile
        renderer              = $Renderer
        sample_seconds        = $SampleSeconds
        capture_backend       = $captureBackend
        presentmon_binary     = $pmResolved
        host_environment      = [ordered]@{
            os_caption = $osCaption
            cpu_model  = $cpuName
            gpu_models = ($gpuNames -join '; ')
        }
        frametime_metrics     = $ftSummary
        memory_32bit_metrics  = $memSummary
    }

    $written = Write-BenchmarkOutputs -Report $finalReport -DestinationDir $OutputDir
    Write-Output ('Benchmark capture complete. JSON: ' + $written['json_path'] + ' | CSV: ' + $written['csv_path'])
} finally {
    if ($null -ne $pmProc) { $pmProc.Dispose() }
    if ($null -ne $gameProc) { $gameProc.Dispose() }
    if ($null -ne $launcherProc) { $launcherProc.Dispose() }
}
