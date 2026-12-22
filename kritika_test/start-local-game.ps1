[CmdletBinding()]
param([int]$TimeoutSeconds = 45, [switch]$AssistIntro, [switch]$KeepFocus, [switch]$Preflight, [switch]$PrepareResourceProfile)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
function Test-ResourceMount([string]$Path) {
    if (Test-Path -LiteralPath $Path -PathType Container) { return $true }
    return (Test-Path -LiteralPath ($Path + '.alp') -PathType Leaf) -and
        (Test-Path -LiteralPath ($Path + '.alph') -PathType Leaf)
}
function New-ClientResourceProfile([string]$Root) {
    $source = Join-Path $Root 'systemconfig.xml'
    $xml = New-Object Xml.XmlDocument
    $xml.PreserveWhitespace = $true
    $xml.XmlResolver = $null
    $reader = [Xml.XmlReader]::Create($source)
    try { $xml.Load($reader) } finally { $reader.Dispose() }
    $changed = $false
    foreach ($node in $xml.SelectNodes('/config/resource/*[@value]')) {
        $raw = $node.GetAttribute('value').Replace('\', '/')
        if ($node.Name -notmatch '^path_[0-9]+$' -or $raw -notmatch '^\.\./Resource/([A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*)$') { continue }
        $relative = 'resource/' + $Matches[1]
        if (Test-ResourceMount (Join-Path $Root $raw)) { continue }
        if (!(Test-ResourceMount (Join-Path $Root $relative))) { continue }
        $node.SetAttribute('value', $relative)
        $changed = $true
    }
    if (!$changed) { return 'systemconfig.xml' }
    $name = 'systemconfig.local-' + [Guid]::NewGuid().ToString('N') + '.xml'
    $output = [IO.File]::Open((Join-Path $Root $name), [IO.FileMode]::CreateNew)
    try { $xml.Save($output) } finally { $output.Dispose() }
    return $name
}
if ($PrepareResourceProfile) {
    New-ClientResourceProfile $PSScriptRoot
    return
}
function Test-Port([int]$Port) {
    $client = New-Object Net.Sockets.TcpClient
    try {
        $pending = $client.ConnectAsync('127.0.0.1', $Port)
        return ($pending.Wait(250) -and $client.Connected)
    }
    catch {
        return $false
    } finally {
        $client.Dispose()
    }
}
function Get-ServerPorts {
    $ports = @{
        game = 23331
        gateway = 23332
        worldstatus = 23333
    }
    $cfg = Join-Path $PSScriptRoot 'ser\config.properties'
    if (Test-Path -LiteralPath $cfg -PathType Leaf) {
        foreach ($raw in Get-Content -LiteralPath $cfg -Encoding UTF8) {
            $line = $raw.Trim()
            if ($line -match '^port\.(game|gateway|worldstatus)\s*=\s*(\d+)$') {
                $ports[$Matches[1]] = [int]$Matches[2]
            }
        }
    }
    return @($ports.game, $ports.gateway, $ports.worldstatus)
}
$script:ServerPorts = Get-ServerPorts
function Test-LocalServer {
    return (Test-Port $script:ServerPorts[0]) -and (Test-Port $script:ServerPorts[1]) -and `
        (Test-Port $script:ServerPorts[2])
}
$exe = Join-Path $PSScriptRoot 'JFZR.exe'
if (!(Test-Path -LiteralPath $exe -PathType Leaf)) {
    throw 'JFZR.exe is missing from the local client directory.'
}
if (Get-Process -Name 'JFZR' -ErrorAction SilentlyContinue | Where-Object {
    $_.Path -eq $exe
}) {
    throw 'This local client is already running.'
}
if (!(Test-LocalServer)) {
    $start = Join-Path $PSScriptRoot 'ser/start-server.cmd'
    if (!(Test-Path -LiteralPath $start -PathType Leaf)) {
        throw 'Missing ser/start-server.cmd.'
    }
    & $start
    if ($LASTEXITCODE -ne 0) {
        throw "Local server startup exited $LASTEXITCODE."
    }
    $deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
    while (!(Test-LocalServer)) {
        if ([DateTime]::UtcNow -ge $deadline) {
            throw ("Local server did not become ready on ports " + ($script:ServerPorts -join ', ') + ".")
        }
        Start-Sleep -Milliseconds 350
    }
}
& (Join-Path $PSScriptRoot 'set-resolution.ps1')
if ($Preflight) {
    $doctor = Join-Path $PSScriptRoot 'diagnose-local-env.ps1'
    $root = Split-Path -Parent $PSScriptRoot
    $report = (& $doctor -GameRoot $root -Json) | ConvertFrom-Json
    $mode = @($report.checks | Where-Object {
        $_.check -eq 'd3d9_mode' -and $_.status -eq 'pass'
    })
    if (!$report.ok -or $mode.Count -ne 1) {
        throw ('Preflight did not confirm local files, endpoints and display ' + `
            'mode; run diagnose-local-env.ps1 for details.')
    }
}
$profileName = New-ClientResourceProfile $PSScriptRoot
$game = $null
$helpers = @()
try {
    $game = Start-Process -FilePath $exe -ArgumentList '--config', $profileName -WorkingDirectory `
        $PSScriptRoot -PassThru
    # Helpers are opt-in. Never steal focus, synthesize keystrokes or start a second client by default.
    foreach ($helper in @(@($AssistIntro, 'skip-intro.ps1'), @($KeepFocus, 'focus-keep.ps1'))) {
        if ([bool]$helper[0]) {
            $script = Join-Path $PSScriptRoot $helper[1]
            $helpers += Start-Process -FilePath 'powershell.exe' -ArgumentList @('-NoProfile', `
                '-NonInteractive', '-File', ('"' + $script + '"')) -WindowStyle Hidden -PassThru
        }
    }
    $game.WaitForExit()
    $code = $game.ExitCode
} finally {
    foreach ($h in $helpers) {
        try {
            if (!$h.HasExited) {
                $h.Kill()
                $h.WaitForExit()
            }
        } finally {
            $h.Dispose()
        }
    }
    if ($null -ne $game) { $game.Dispose() }
    if ($profileName -ne 'systemconfig.xml') {
        [IO.File]::Delete((Join-Path $PSScriptRoot $profileName))
    }
}
if ($Preflight) {
    $after = (& $doctor -GameRoot $root -Json) | ConvertFrom-Json
    $after.checks | Where-Object {
        $_.check -eq 'client_log'
    } | ForEach-Object {
        Write-Output $_.detail
    }
}
if ($code -ne 0) {
    throw "JFZR.exe exited $code. Check the client configuration and use diagnostic logging if needed."
}
