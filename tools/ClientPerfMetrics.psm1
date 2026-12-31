# 【模块职责】解析本机计时与 PresentMon 导出；不负责启动程序或修改游戏配置。
# 【上下游】bench-client-perf.ps1 调用标记读取、百分位和低帧函数；所有时长来自输入，未读到不补零。
# 【线程模型与不变量】每份日志独立游标；按有效样本数选主交换链，显式分类统计脏样本并保留大卡顿尖峰。
# 【修改指南】先跑现有入口 -SelfTest。软渲染或离线样本不是实体显卡性能。
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$markRegex = [ordered]@{
    world_status = ('(?i)\bWorldStatus(?:Service)?\s*(?:(?:is\s+)?connected|[: ' + `
        '-]+(?:connect(?:ed|ion\s+succeeded)|success))\b')
    gateway_logon = '(?i)(?:\bGateway[ \t:./_-]*(?:System[ \t:./_-]*)?LogOn\b|\[Client\]\s+LogOn Request[. :])'
    join_village = '(?i)(?:\bJoinVillage\b|\bRequestJoinVillage\b)(?!\s+\[ignorefirstplay\])'
    stage_load_request = '(?i)\bStageLoadRequest\b'
    village_load_end = `
        '(?i)(?:\bVillageLoadEnd\b|\bvillage load end[.]|\b(?:opcode|packet|recv)\b.{0,40}\b0x305a\b)'
}
$traceRegex = ('^(\d+),(launcher_start|adapter_profile_index|sequential_warmup_m' + `
    'ib|server_probe|server_start|server_ports_ready|display_option_p' + `
    'repared|desktop_refresh_hz|client_launch_requested|client_starte' + `
    'd|window_visible|window_timeout|warmup_bytes|warmup_completed_fi' + `
    'les|client_exit),(-?\d+)$')

function New-Reader([string]$Path, [long]$Base = 0) {
    return @{
        path = $Path
        at = $Base
        original_at = $Base
        tail = ''
        decoder = $null
        capped = $false
        read_retries = 0
    }
}
function Get-DiagnosticLine($Reader) {
    if ($Reader.capped -or !$Reader.path -or ![IO.File]::Exists($Reader.path)) {
        return
    }
    $stream = $null
    try {
        $stream = [IO.File]::Open($Reader.path, [IO.FileMode]::Open, [IO.FileAccess]::Read,
        ([IO.FileShare]::ReadWrite -bor [IO.FileShare]::Delete))
        if ($stream.Length -lt $Reader.at) {
            $Reader.capped = $true
            return
        }
        if ($stream.Length -eq $Reader.at) {
            return
        }
        $remaining = 64MB - ($Reader.at - $Reader.original_at)
        if ($remaining -le 0) {
            $Reader.capped = $true
            return
        }
        if ($null -eq $Reader.decoder) {
            $probe = New-Object byte[] 12
            $n = $stream.Read($probe, 0, $probe.Length)
            if ($n -lt 4) {
                return
            }
            $enc = [Text.Encoding]::UTF8
            if (($probe[0] -eq 255 -and $probe[1] -eq 254) -or
            ($probe[1] -eq 0 -and $probe[3] -eq 0)) {
                $enc = [Text.Encoding]::Unicode
            }
            elseif ($probe[0] -eq 254 -and $probe[1] -eq 255) {
                $enc = [Text.Encoding]::BigEndianUnicode
            }
            $Reader.decoder = $enc.GetDecoder()
            if ($Reader.at -eq 0 -and $probe[0] -eq 239 -and $probe[1] -eq 187 -and $probe[2] -eq 191) {
                $Reader.at = 3
            }
            if ($Reader.at -eq 0 -and (($probe[0] -eq 255 -and $probe[1] -eq 254) -or
            ($probe[0] -eq 254 -and $probe[1] -eq 255))) {
                $Reader.at = 2
            }
        }
        $stream.Position = $Reader.at
        $size = [int][Math]::Min([long]262144, [Math]::Min([long]$remaining, [long]($stream.Length - $Reader.at)))
        if ($size -le 0) {
            return
        }
        $bytes = New-Object byte[] $size
        $n = $stream.Read($bytes, 0, $size)
        $chars = New-Object char[] ($n + 4)
        $got = $Reader.decoder.GetChars($bytes, 0, $n, $chars, 0, $false)
        $Reader.at += $n
        $text = $Reader.tail + [string]::new($chars, 0, $got)
        $lines = $text.Split([char]10)
        $Reader.tail = $lines[$lines.Length - 1]
        if ($Reader.tail.Length -gt 8192) {
            $Reader.tail = ''
        }
        for ($i = 0; $i -lt $lines.Length - 1; $i++) {
            if ($lines[$i].Length -le 8192) {
                Write-Output $lines[$i].TrimEnd([char]13)
            }
        }
    } catch [IO.IOException] {
        # Native log rotation can temporarily hold a handle. Record the retry; do not call it a marker.
        $Reader.read_retries++
    } finally {
        if ($null -ne $stream) {
            $stream.Dispose()
        }
    }
}
function Read-Markers($Reader, [string]$Source, $Events, [long]$At) {
    foreach ($line in @(Get-DiagnosticLine $Reader)) {
        foreach ($name in $markRegex.Keys) {
            if (!$Events.ContainsKey($name) -and $line -match $markRegex[$name]) {
                $Events[$name] = [ordered]@{
                    observed_ms = $At
                    source = $Source
                }
            }
        }
    }
}
function Trace-Values([string]$Path) {
    $map = @{}
    if ([IO.File]::Exists($Path)) {
        $stream = [IO.File]::Open($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
        $reader = New-Object IO.StreamReader($stream, [Text.Encoding]::ASCII)
        try {
            while ($null -ne ($line = $reader.ReadLine())) {
                if ($line -cmatch $traceRegex -and !$map.ContainsKey($Matches[2])) {
                    $map[$Matches[2]] = [ordered]@{
                        ms = [long]$Matches[1]
                        value = [long]$Matches[3]
                    }
                }
            }
        } finally {
            $reader.Dispose()
        }
    }
    return $map
}
function Percentile($Samples, [double]$Ratio) {
    $ordered = @($Samples | Sort-Object)
    if ($ordered.Count -eq 0) {
        return $null
    }
    $i = [int][Math]::Max(0, ([Math]::Ceiling($ordered.Count * $Ratio) - 1))
    return [Math]::Round([double]$ordered[$i], 3)
}
function Get-ClientPerfMarkerNames {
    return $markRegex.Keys
}

function New-InvalidSampleCounts {
    return [ordered]@{
        total = 0
        negative = 0
        zero = 0
        nan_or_non_numeric = 0
        infinity = 0
    }
}

function Resolve-FrameDurationSample($Row) {
    $field = $Row.PSObject.Properties['MsBetweenPresents']
    if ($null -eq $field) { $field = $Row.PSObject.Properties['FrameTime'] }
    if ($null -eq $field -or $null -eq $field.Value) {
        return @{ valid = $false; reason = 'nan_or_non_numeric'; value = $null }
    }
    $raw = ([string]$field.Value).Trim()
    $value = 0.0
    $parsed = [double]::TryParse($raw, [Globalization.NumberStyles]::Float,
        [Globalization.CultureInfo]::InvariantCulture, [ref]$value)
    if (!$parsed) {
        if ($raw -match '^(?i)[+-]?inf(?:inity)?$') {
            return @{ valid = $false; reason = 'infinity'; value = $null }
        }
        return @{ valid = $false; reason = 'nan_or_non_numeric'; value = $null }
    }
    if ([double]::IsNaN($value)) {
        return @{ valid = $false; reason = 'nan_or_non_numeric'; value = $null }
    }
    if ([double]::IsInfinity($value)) {
        return @{ valid = $false; reason = 'infinity'; value = $null }
    }
    if ($value -lt 0) { return @{ valid = $false; reason = 'negative'; value = $null } }
    if ($value -eq 0) { return @{ valid = $false; reason = 'zero'; value = $null } }
    return @{ valid = $true; reason = $null; value = $value }
}

function Get-SlowestFractionFps($Sorted, [double]$Fraction) {
    $limit = [int][Math]::Ceiling($Sorted.Count * $Fraction)
    $sum = 0.0
    for ($offset = 1; $offset -le $limit; $offset++) {
        $sum += $Sorted[$Sorted.Count - $offset]
    }
    return [Math]::Round(1000 / ($sum / $limit), 2)
}

function Get-OrderedFrameRank($Sorted, [double]$Fraction) {
    $index = [int][Math]::Ceiling($Sorted.Count * $Fraction) - 1
    return [Math]::Round($Sorted[$index], 3)
}

function Select-DominantSwapChain($Groups) {
    # Equal valid-sample chains use an explicit case-insensitive name order, independent of CSV row order.
    $winner = $null
    foreach ($key in $Groups.Keys) {
        $candCount = $Groups[$key].samples.Count
        if ($null -eq $winner -or $candCount -gt $Groups[$winner].samples.Count -or
            ($candCount -eq $Groups[$winner].samples.Count -and
             [StringComparer]::OrdinalIgnoreCase.Compare([string]$key, [string]$winner) -lt 0)) {
            $winner = $key
        }
    }
    return $winner
}

function Format-FrameSummaryResult($Samples, [int]$ObservedSwapchains, [double]$StutterThresholdMs, $Invalid, [int]$TotalRows) {
    $threshold = [Math]::Round($StutterThresholdMs, 3)
    if (!$Samples.Count) {
        return [ordered]@{
            slowest_point_one_percent_fps = $null
            samples = 0
            observed_swapchains = $ObservedSwapchains
            p50_ms = $null
            p95_ms = $null
            p99_ms = $null
            max_ms = $null
            avg_fps = $null
            slowest_one_percent_fps = $null
            stutter_threshold_ms = $threshold
            stutter_frames = 0
            stutter_frame_ratio = $null
            invalid_samples = $Invalid
            total_rows = $TotalRows
        }
    }
    $Samples.Sort()
    $sum = 0.0
    $stutterFrames = 0
    foreach ($sample in $Samples) {
        $sum += $sample
        if ($sample -gt $StutterThresholdMs) { $stutterFrames++ }
    }
    $pointOne = $null
    if ($Samples.Count -ge 1000) { $pointOne = Get-SlowestFractionFps $Samples 0.001 }
    return [ordered]@{
        slowest_point_one_percent_fps = $pointOne
        samples = $Samples.Count
        observed_swapchains = $ObservedSwapchains
        p50_ms = Get-OrderedFrameRank $Samples 0.50
        p95_ms = Get-OrderedFrameRank $Samples 0.95
        p99_ms = Get-OrderedFrameRank $Samples 0.99
        max_ms = [Math]::Round($Samples[$Samples.Count - 1], 3)
        avg_fps = [Math]::Round(1000.0 / ($sum / $Samples.Count), 2)
        slowest_one_percent_fps = Get-SlowestFractionFps $Samples 0.01
        stutter_threshold_ms = $threshold
        stutter_frames = $stutterFrames
        stutter_frame_ratio = [Math]::Round($stutterFrames / [double]$Samples.Count, 6)
        invalid_samples = $Invalid
        total_rows = $TotalRows
    }
}

function Frame-Summary([string]$Path, [double]$StutterThresholdMs = 33.333) {
    if (!$Path -or ![IO.File]::Exists($Path)) { return $null }
    $groups = @{}
    $hasAddresses = $false
    $totalRows = 0
    $invalid = New-InvalidSampleCounts
    Import-Csv -LiteralPath $Path | ForEach-Object {
        $totalRows++
        $address = $_.PSObject.Properties['SwapChainAddress']
        $key = ''
        if ($null -ne $address) {
            $key = [string]$address.Value
            $hasAddresses = $true
        }
        if (!$groups.ContainsKey($key)) {
            $groups[$key] = @{ rows = 0; samples = New-Object 'System.Collections.Generic.List[double]' }
        }
        $group = $groups[$key]
        $group.rows++
        $parsed = Resolve-FrameDurationSample $_
        if ($parsed.valid) {
            $group.samples.Add($parsed.value)
        } else {
            $invalid.total++
            $invalid[$parsed.reason]++
        }
    }
    if (!$totalRows -or !$groups.Count) { return $null }
    $winner = Select-DominantSwapChain $groups
    $observed = $(if ($hasAddresses) { $groups.Count } else { 0 })
    return Format-FrameSummaryResult $groups[$winner].samples $observed $StutterThresholdMs $invalid $totalRows
}

function Test-ClientFrameDirtyCases([string]$File) {
    [IO.File]::WriteAllLines($File, [string[]]@(
        'MsBetweenPresents', '16', '300', '-5', '0', 'NaN', 'abc', 'Infinity', '-Infinity'
    ))
    $dirty = Frame-Summary $File
    if ($dirty.samples -ne 2 -or $dirty.total_rows -ne 8 -or $dirty.max_ms -ne 300 -or
        $dirty.stutter_frames -ne 1 -or $dirty.stutter_frame_ratio -ne 0.5 -or
        $dirty.invalid_samples.total -ne 6 -or $dirty.invalid_samples.negative -ne 1 -or
        $dirty.invalid_samples.zero -ne 1 -or $dirty.invalid_samples.nan_or_non_numeric -ne 2 -or
        $dirty.invalid_samples.infinity -ne 2) {
        throw 'Dirty sample classification or 300ms spike preservation failed.'
    }
    $hijack = New-Object 'System.Collections.Generic.List[string]'
    $hijack.Add('SwapChainAddress,MsBetweenPresents')
    for ($i = 0; $i -lt 499; $i++) { $hijack.Add('0xBAD,NaN') }
    $hijack.Add('0xBAD,8')
    for ($i = 0; $i -lt 400; $i++) { $hijack.Add('0xGOOD,16.6') }
    [IO.File]::WriteAllLines($File, $hijack.ToArray())
    $elected = Frame-Summary $File
    if ($elected.samples -ne 400 -or $elected.max_ms -ne 16.6 -or $elected.total_rows -ne 900 -or
        $elected.invalid_samples.total -ne 499 -or $elected.invalid_samples.nan_or_non_numeric -ne 499) {
        throw 'Dirty swapchain hijacked dominant swapchain election.'
    }
    [IO.File]::WriteAllLines($File, [string[]]@('MsBetweenPresents', '-1', '0', 'NaN', 'Infinity'))
    $allDirty = Frame-Summary $File
    if ($null -eq $allDirty -or $allDirty.samples -ne 0 -or $allDirty.total_rows -ne 4 -or
        $null -ne $allDirty.p50_ms -or $null -ne $allDirty.max_ms -or $null -ne $allDirty.avg_fps -or
        $null -ne $allDirty.stutter_frame_ratio -or $allDirty.invalid_samples.total -ne 4) {
        throw 'All-dirty CSV diagnostic summary failed.'
    }
    [IO.File]::WriteAllLines($File, [string[]]@('MsBetweenPresents'))
    if ($null -ne (Frame-Summary $File)) {
        throw 'Empty CSV should still return null.'
    }
}

function Test-ClientFrameMetrics([string]$Directory) {
    $file = Join-Path $Directory 'frames.csv'
    [IO.File]::WriteAllLines($file, [string[]]@('FrameTime', '2.5', '4', '0', '10'))
    $f = Frame-Summary $file
    if ($f.samples -ne 3 -or $f.p50_ms -ne 4 -or $f.p99_ms -ne 10 -or $f.max_ms -ne 10 -or
        $f.slowest_one_percent_fps -ne 100 -or $f.total_rows -ne 4 -or $f.invalid_samples.zero -ne 1) {
        throw 'Frame-stat arithmetic failed.'
    }
    $capture = New-Object 'System.Collections.Generic.List[string]'
    $capture.Add('SwapChainAddress,MsBetweenPresents')
    for ($value = 1; $value -le 1000; $value++) {
        $capture.Add(('a,' + $value))
        if ($value -le 120) { $capture.Add('b,3000') }
    }
    $capture.Add('a,NaN')
    [IO.File]::WriteAllLines($file, $capture.ToArray())
    $record = Frame-Summary $file
    if ($record.observed_swapchains -ne 2 -or $record.samples -ne 1000 -or
        $record.p50_ms -ne 500 -or $record.p95_ms -ne 950 -or $record.p99_ms -ne 990 -or
        $record.max_ms -ne 1000 -or $record.stutter_frames -ne 967 -or
        $record.invalid_samples.nan_or_non_numeric -ne 1 -or
        $record.slowest_one_percent_fps -ne [Math]::Round(1000/995.5, 2) -or
        $record.slowest_point_one_percent_fps -ne 1) {
        throw 'Dominant-chain 1%/0.1% statistics changed.'
    }
    Test-ClientFrameDirtyCases $file
}
Export-ModuleMember -Function New-Reader,Read-Markers,Trace-Values,Percentile,Frame-Summary,Get-ClientPerfMarkerNames,Test-ClientFrameMetrics
