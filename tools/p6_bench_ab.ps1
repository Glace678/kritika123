[CmdletBinding()]
param([string]$GameRoot, [string]$PresentMonExe, [string]$Destination,
[ValidateRange(1, 20)][int]$Pairs = 5,
[ValidateSet('flagship-144hz-rtx', 'esports-240hz-lowlatency', 'balanced-120hz-physx', 'handheld-60hz-eco')]
[string]$Profile = 'flagship-144hz-rtx',
[string]$WriteWhiteBoxTemplate, [string]$WhiteBoxInput, [string]$AggregateTrials, [string]$SummaryOut,
[switch]$SelfTest)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$spec = [ordered]@{
    collision = [ordered]@{
        barrier_mm = 'positive'
        approach_mps = 'positive'
        penetration_detected = 'bool'
    }
    airborne = [ordered]@{
        apex_m = 'number'
        time_to_landing_ms = 'positive'
        discontinuity_detected = 'bool'
    }
    knockback = [ordered]@{
        distance_m = 'number'
        duration_ms = 'positive'
        stable_after_recovery = 'bool'
    }
}

function Property($Object, [string]$Key) {
    if ($null -eq $Object) {
        return $null
    }
    if ($Object -is [Collections.IDictionary]) {
        if ($Object.Contains($Key)) {
            return $Object[$Key]
        }
        return $null
    }
    $prop = $Object.PSObject.Properties[$Key]
    if ($null -ne $prop) {
        return $prop.Value
    }
    return $null
}

function Assert-Value($Value, [string]$Kind, [string]$Context) {
    if ($null -eq $Value) {
        return
    }
    if ($Kind -eq 'bool') {
        if ($Value -isnot [bool]) {
            throw ('Expected a Boolean or null: ' + $Context)
        }
        return
    }
    if (($Value -isnot [int]) -and ($Value -isnot [long]) -and ($Value -isnot [double]) -and
    ($Value -isnot [decimal]) -and ($Value -isnot [float])) {
        throw ('Expected a finite number or null: ' + $Context)
    }
    $num = [double]$Value
    if ([double]::IsNaN($num) -or [double]::IsInfinity($num) -or $num -lt 0 -or
    ($Kind -eq 'positive' -and $num -le 0)) {
        throw ('Invalid measurement: ' + $Context)
    }
}

function Read-Json([string]$Path) {
    if (!$Path) {
        return $null
    }
    $source = [IO.FileInfo]$Path
    if (!$source.Exists -or $source.Length -gt 16MB) {
        throw ('Missing or oversized input: ' + $Path)
    }
    return (ConvertFrom-Json -InputObject ([IO.File]::ReadAllText($source.FullName)))
}

function Write-NewJson([string]$Path, $Value) {
    $encoded = New-Object Text.UTF8Encoding($false)
    $bytes = $encoded.GetBytes((ConvertTo-Json -InputObject $Value -Depth 14) + [Environment]::NewLine)
    $file = [IO.File]::Open($Path, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::Read)
    try {
        $file.Write($bytes, 0, $bytes.Length)
    }
    finally {
        $file.Dispose()
    }
}

function New-RunOrder([int]$Count) {
    $rows = @()
    for ($i = 1; $i -le $Count; $i++) {
        $order = @('base', 'tuned')
        if ($i % 2 -eq 0) {
            $order = @('tuned', 'base')
        }
        foreach ($c in $order) {
            $rows += [ordered]@{
                pair = $i
                cohort = $c
            }
        }
    }
    return $rows
}

function Empty-Observation {
    $o = [ordered]@{}
    foreach ($group in $spec.Keys) {
        $o[$group] = [ordered]@{}
        foreach ($k in $spec[$group].Keys) {
            $o[$group][$k] = $null
        }
    }
    return $o
}

function New-Template([int]$Count) {
    $entries = @()
    foreach ($r in @(New-RunOrder $Count)) {
        $entries += [ordered]@{
            pair = $r.pair
            cohort = $r.cohort
            observed = (Empty-Observation)
        }
    }
    return [ordered]@{
        version = 1
        source = 'local_manual_observations'
        entries = $entries
        instructions = ('Use the same offline map, character, input, camera and ' + `
            'obstacle. Leave every unobserved item null. No credentials or ' + `
            'private logs.')
    }
}

function Row-Key($Row, [int]$Count) {
    $pair = Property $Row 'pair'
    $side = Property $Row 'cohort'
    if (($pair -isnot [int] -and $pair -isnot [long]) -or $pair -lt 1 -or $pair -gt $Count -or
    ($side -cne 'base' -and $side -cne 'tuned')) {
        throw 'Invalid pair or cohort key.'
    }
    return ("$pair/$side")
}

function Index-ByRun($Rows, [int]$Count) {
    $seen = @{}
    foreach ($row in @($Rows)) {
        if ($null -eq $row) {
            continue
        }
        $k = Row-Key $row $Count
        if ($seen.ContainsKey($k)) {
            throw ('Duplicate measurements for ' + $k)
        }
        $seen[$k] = $row
    }
    return $seen
}

function Observations($Record) {
    $result = Empty-Observation
    foreach ($g in $spec.Keys) {
        foreach ($f in $spec[$g].Keys) {
            $v = Property (Property (Property $Record 'observed') $g) $f
            Assert-Value $v $spec[$g][$f] ($g + '.' + $f)
            $result[$g][$f] = $v
        }
    }
    return $result
}

function Fileset-Row($Run, $Trial, $Observed) {
    $capture = Property $Trial 'presentmon'
    $samples = Property $capture 'samples'
    Assert-Value $samples 'positive' 'PresentMon samples'
    $m = [ordered]@{
        samples = $samples
        p50_ms = $null
        p95_ms = $null
        p99_ms = $null
        one_percent_low_fps = $null
        point_one_percent_low_fps = $null
    }
    if ($null -ne $samples) {
        if ($samples -ne [Math]::Floor($samples)) {
            throw 'Frame sample count must be integral.'
        }
        foreach ($k in @('p50_ms', 'p95_ms', 'p99_ms')) {
            $v = Property $capture $k
            Assert-Value $v 'positive' $k
            $m[$k] = $v
        }
        $m.one_percent_low_fps = Property $capture 'slowest_one_percent_fps'
        if ($samples -ge 1000) {
            $m.point_one_percent_low_fps = Property $capture 'slowest_point_one_percent_fps'
        }
        Assert-Value $m.one_percent_low_fps 'positive' '1% Low'
        Assert-Value $m.point_one_percent_low_fps 'positive' '0.1% Low'
    }
    $virtual = Property $Trial 'peak_virtual_bytes'
    Assert-Value $virtual 'number' 'virtual bytes'
    if ($virtual -eq 0) {
        $virtual = $null
    } # no process samples in the original collector
    return [ordered]@{
        pair = $Run.pair
        cohort = $Run.cohort
        launcher_exit = (Property $Trial 'launcher_exit')
        client_window_ms = (Property $Trial 'window_visible_ms')
        village_load_ms = (Property $Trial 'join_village_to_end_ms')
        peak_virtual_bytes = $virtual
        presentmon = $m
        whitebox = (Observations $Observed)
    }
}

function Median($Values) {
    $actual = @($Values | Where-Object {
        $null -ne $_
    } | Sort-Object)
    if (!$actual.Count) {
        return $null
    }
    $mid = [int][Math]::Floor($actual.Count / 2)
    if ($actual.Count % 2) {
        return [double]$actual[$mid]
    }
    return (([double]$actual[$mid - 1] + [double]$actual[$mid]) / 2)
}

function Cohort-Summary($Rows, [string]$Side) {
    $matching = @($Rows | Where-Object {
        $_.cohort -ceq $Side
    })
    $white = [ordered]@{}
    foreach ($g in $spec.Keys) {
        $white[$g] = [ordered]@{}
        foreach ($f in $spec[$g].Keys) {
            $values = @($matching | ForEach-Object {
                $_.whitebox[$g][$f]
            } | Where-Object {
                $null -ne $_
            })
            if (!$values.Count) {
                $white[$g][$f] = $null
            }
            elseif ($spec[$g][$f] -eq 'bool') {
                $trueCount = @($values | Where-Object {
                    $_ -eq $true
                }).Count
                $white[$g][$f] = [ordered]@{
                    sample_count = $values.Count
                    true_count = $trueCount
                    false_count = ($values.Count - $trueCount)
                }
            } else {
                $white[$g][$f] = [ordered]@{
                    sample_count = $values.Count
                    median = (Median $values)
                }
            }
        }
    }
    $frames = [ordered]@{}
    foreach ($f in @('p50_ms', 'p95_ms', 'p99_ms', 'one_percent_low_fps', 'point_one_percent_low_fps')) {
        $frames[$f] = Median @($matching | ForEach-Object {
            $_.presentmon[$f]
        })
    }
    $bytes = @($matching | ForEach-Object {
        $_.peak_virtual_bytes
    } | Where-Object {
        $null -ne $_
    })
    $peak = $null
    if ($bytes.Count) {
        $peak = ($bytes | Measure-Object -Maximum).Maximum
    }
    return [ordered]@{
        trials_with_frame_samples = @($matching | Where-Object {
            $null -ne $_.presentmon.samples
        }).Count
        max_peak_virtual_bytes = $peak
        median_of_trial_presentmon_metrics = $frames
        whitebox = $white
    }
}

function Join-Evidence($Trials, $White, [int]$Count, [string]$Source) {
    if ($null -ne $White -and ((Property $White 'version') -ne 1 -or
    (Property $White 'source') -cne 'local_manual_observations')) {
        throw 'Unsupported whitebox input schema.'
    }
    $t = Index-ByRun $Trials $Count
    $w = Index-ByRun (Property $White 'entries') $Count
    $rows = @()
    foreach ($r in @(New-RunOrder $Count)) {
        $k = Row-Key $r $Count
        $rows += Fileset-Row $r $t[$k] $w[$k]
    }
    return [ordered]@{
        version = 1
        source = $Source
        profile = $Profile
        pairs = $Count
        trials = $rows
        cohorts = [ordered]@{
            base = (Cohort-Summary $rows 'base')
            tuned = (Cohort-Summary $rows 'tuned')
        }
        physics_source = 'manual local observation input; null means not measured; not the fixed-step model'
        statistics_scope = `
            'medians of each trial statistic, not pooled frames; 0.1% requires >=1000 frames per trial'
    }
}

if ($SelfTest) {
    $m = New-Template 2
    $m.entries[0].observed.collision.penetration_detected = $false
    $m.entries[0].observed.airborne.apex_m = 1.25
    $r = [ordered]@{
        pair = 1
        cohort = 'base'
        peak_virtual_bytes = 0
        presentmon = [ordered]@{
            samples = 99
            p50_ms = 5
            p95_ms = 8
            p99_ms = 11
            slowest_one_percent_fps = 100
            slowest_point_one_percent_fps = 2
        }
    }
    $x = Join-Evidence @($r) $m 2 'synthetic self-test only'
    if ($x.trials.Count -ne 4 -or $x.trials[2].cohort -cne 'tuned' -or
    $null -ne $x.trials[0].presentmon.point_one_percent_low_fps -or
    $null -ne $x.trials[0].peak_virtual_bytes -or
    $x.cohorts.base.whitebox.collision.penetration_detected.false_count -ne 1 -or
    $x.cohorts.base.whitebox.airborne.apex_m.median -ne 1.25 -or
    $null -ne $x.cohorts.tuned.median_of_trial_presentmon_metrics.p50_ms) {
        throw 'Whitebox self-test failed.'
    }
    $rejected = $false
    try {
        $null = Join-Evidence @($r, $r) $m 2 'duplicate test'
    } catch {
        $rejected = $true
    }
    if (!$rejected) {
        throw 'Duplicate trial accepted.'
    }
    & (Join-Path $PSScriptRoot 'bench-client-perf.ps1') -SelfTest
    Write-Output ('PASS: AB/BA evidence join, zero/null distinction, manual false ' + `
        'observation, tail sample gate and duplicate guard.')
    return
}

if ($WriteWhiteBoxTemplate) {
    if ($AggregateTrials -or $WhiteBoxInput -or $GameRoot -or $SummaryOut) {
        throw 'Template generation is separate.'
    }
    Write-NewJson $WriteWhiteBoxTemplate (New-Template $Pairs)
    return
}
$observed = Read-Json $WhiteBoxInput
if ($AggregateTrials) {
    if (!$SummaryOut -or $GameRoot) {
        throw 'Supply -SummaryOut for an independent offline evidence join.'
    }
    Write-NewJson $SummaryOut (Join-Evidence (Read-Json $AggregateTrials) $observed $Pairs `
        'supplied offline trials')
    return
}
if (!$GameRoot -or !$Destination) {
    throw 'Supply -GameRoot and a fresh -Destination, or use -WriteWhiteBoxTemplate.'
}
if ($SummaryOut) {
    throw 'Live output is always written under -Destination.'
}
$argMap = @{
    GameRoot = $GameRoot
    Destination = $Destination
    Pairs = $Pairs
    Profile = $Profile
}
if ($PresentMonExe) {
    $argMap['PresentMonExe'] = $PresentMonExe
}
& (Join-Path $PSScriptRoot 'bench-client-perf.ps1') @argMap
$trials = Read-Json (Join-Path $Destination 'trials.json')
Write-NewJson (Join-Path $Destination 'p6-whitebox-summary.json') (Join-Evidence $trials $observed $Pairs `
    'windows trial collector')
if (!$WhiteBoxInput) {
    Write-NewJson (Join-Path $Destination 'physics-checklist.json') (New-Template $Pairs)
}
& python (Join-Path $PSScriptRoot 'p6_physx_sim_audit.py') --out (Join-Path $Destination 'physics-model.json')
if ($LASTEXITCODE -ne 0) {
    throw 'Physics consistency model did not pass. It is separate from measurements.'
}
