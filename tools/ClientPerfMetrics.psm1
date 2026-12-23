# 【模块职责】解析本机计时与 PresentMon 导出；不负责启动程序或修改游戏配置。
# 【上下游】bench-client-perf.ps1 调用标记读取、百分位和低帧函数；所有时长来自输入，未读到不补零。
# 【线程模型与不变量】每份日志独立游标；按原始行数选主交换链，最终只对其数值时长排序一次。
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

function Get-FrameDurationMs($Row) {
    $field = $Row.PSObject.Properties['MsBetweenPresents']
    if ($null -eq $field) { $field = $Row.PSObject.Properties['FrameTime'] }
    $value = 0.0
    if ($null -ne $field -and [double]::TryParse($field.Value, [Globalization.NumberStyles]::Float,
        [Globalization.CultureInfo]::InvariantCulture, [ref]$value) -and $value -gt 0 -and
        ![double]::IsInfinity($value)) {
        return $value
    }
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

function Frame-Summary([string]$Path) {
    if (!$Path -or ![IO.File]::Exists($Path)) { return $null }
    $groups = @{}
    $hasAddresses = $false
    Import-Csv -LiteralPath $Path | ForEach-Object {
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
        $duration = Get-FrameDurationMs $_
        if ($null -ne $duration) { $group.samples.Add($duration) }
    }
    if (!$groups.Count) { return $null }
    # Equal-sized chains use an explicit case-insensitive name order, independent of CSV row order.
    $winner = $null
    foreach ($key in $groups.Keys) {
        if ($null -eq $winner -or $groups[$key].rows -gt $groups[$winner].rows -or
            ($groups[$key].rows -eq $groups[$winner].rows -and
             [StringComparer]::OrdinalIgnoreCase.Compare([string]$key, [string]$winner) -lt 0)) {
            $winner = $key
        }
    }
    $samples = $groups[$winner].samples
    if (!$samples.Count) { return $null }
    $samples.Sort()
    $pointOne = $null
    if ($samples.Count -ge 1000) { $pointOne = Get-SlowestFractionFps $samples 0.001 }
    return [ordered]@{
        slowest_point_one_percent_fps = $pointOne
        samples = $samples.Count
        observed_swapchains = $(if ($hasAddresses) { $groups.Count } else { 0 })
        p50_ms = Get-OrderedFrameRank $samples 0.50
        p95_ms = Get-OrderedFrameRank $samples 0.95
        p99_ms = Get-OrderedFrameRank $samples 0.99
        slowest_one_percent_fps = Get-SlowestFractionFps $samples 0.01
    }
}

function Test-ClientFrameMetrics([string]$Directory) {
    $file = Join-Path $Directory 'frames.csv'
    [IO.File]::WriteAllLines($file, [string[]]@('FrameTime', '2.5', '4', '0', '10'))
    $f = Frame-Summary $file
    if ($f.samples -ne 3 -or $f.p50_ms -ne 4 -or $f.p99_ms -ne 10 -or $f.slowest_one_percent_fps -ne 100) {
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
        $record.slowest_one_percent_fps -ne [Math]::Round(1000/995.5, 2) -or $record.slowest_point_one_percent_fps -ne 1) {
        throw 'Dominant-chain 1%/0.1% statistics changed.'
    }
}
Export-ModuleMember -Function New-Reader,Read-Markers,Trace-Values,Percentile,Frame-Summary,Get-ClientPerfMarkerNames,Test-ClientFrameMetrics
