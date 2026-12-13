[CmdletBinding()]
param([string]$GameRoot, [string]$Destination, [string]$PresentMonExe,
[ValidateRange(1, 20)][int]$Pairs = 3,
[ValidateSet('ultrabook-intel-cool-45fps', 'ultrabook-intel-60fps', 'desktop-gpu-balanced-144hz', `
    'desktop-gpu-max-144hz')]
[string]$Profile = 'ultrabook-intel-cool-45fps', [switch]$SelfTest)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$runner = Join-Path $PSScriptRoot 'bench-client-perf.ps1'
if ($SelfTest) {
    & $runner -SelfTest -Profile $Profile
    Write-Output 'PASS: P9 benchmark profile + launcher stage parser (no hardware telemetry)'
    return
}
if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    throw 'Windows 11 required'
}
if (!$Destination -or !$GameRoot -or (Test-Path -LiteralPath $Destination)) {
    throw 'Specify a local game directory and a new output directory.'
}
$dest = [IO.Path]::GetFullPath($Destination)
[void][IO.Directory]::CreateDirectory($dest)
$sampleFile = Join-Path $dest 'thermal.csv'
$job = Start-Job -ArgumentList $sampleFile -ScriptBlock {
    param($OutputPath)
    $ErrorActionPreference = 'Stop'
    while ($true) {
        $thermal = $null
        try {
            $raw = @(Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature `
                -OperationTimeoutSec 3 |
            ForEach-Object {
                [double]$_.CurrentTemperature * 0.1 - 273.15
            } |
            Where-Object {
                $_ -gt -10 -and $_ -lt 125
            })
            if ($raw.Count -gt 0) {
                $thermal = [math]::Round(($raw | Measure-Object -Maximum).Maximum, 2)
            }
        } catch {}
        $clock = $null
        try {
            $cpu = @(Get-CimInstance Win32_Processor -OperationTimeoutSec 3)
            if ($cpu.Count -gt 0) {
                $clock = $cpu[0].CurrentClockSpeed
            }
        } catch {}
        $app = @(Get-Process -Name JFZR -ErrorAction SilentlyContinue)
        $rss = $null
        if ($app.Count) {
            $rss = [math]::Round(($app | Measure-Object WorkingSet64 -Sum).Sum / 1MB, 1)
        }
        [pscustomobject]@{
            utc = [DateTime]::UtcNow.ToString('o')
            acpi_zone_max_c = $thermal
            cpu_mhz = $clock
            client_rss_mib = $rss
            client_process_count = $app.Count
        } | Export-Csv -Path $OutputPath -Encoding UTF8 -NoTypeInformation -Append
        Start-Sleep -Seconds 2
    }
}
try {
    $settings = @{
        GameRoot = $GameRoot
        Destination = (Join-Path $dest 'runs')
        Profile = $Profile
        Pairs = $Pairs
    }
    if ($PresentMonExe) {
        $settings['PresentMonExe'] = $PresentMonExe
    }
    & $runner @settings
} finally {
    Stop-Job -Job $job
    Receive-Job -Job $job -ErrorAction Continue
    Remove-Job -Job $job
}
if (!(Test-Path -LiteralPath $sampleFile)) {
    throw 'Thermal collector did not start.'
}
$series = @(Import-Csv -LiteralPath $sampleFile)
$measured = @($series | Where-Object {
    $_.acpi_zone_max_c -ne ''
})
[pscustomobject]@{
    profile = $Profile
    samples = $series.Count
    thermal_samples = $measured.Count
    scope = 'ACPI zones are not CPU junction temperatures. Blank fields mean unavailable. No power inferred.'
    frame_source = $(if ($PresentMonExe) {
        'PresentMon where available'
    } else {
        'not measured'
    })
} |
ConvertTo-Json | Set-Content -LiteralPath (Join-Path $dest 'sensors.json') -Encoding UTF8
