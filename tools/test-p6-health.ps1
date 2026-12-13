[CmdletBinding()]
param([Parameter(Mandatory = $true)][string]$LauncherExe)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    throw 'Native launcher test needs Windows. It does not launch the game.'
}
$source = [IO.FileInfo]$LauncherExe
if (!$source.Exists) {
    throw 'Provide a launcher built from the reviewed C# source.'
}
$fixture = Join-Path ([IO.Path]::GetTempPath()) ('p6-health-fixture-' + [Guid]::NewGuid().ToString('N'))
$null = [IO.Directory]::CreateDirectory($fixture)
function Call-Health([string]$Exe, [string]$Output, [int]$ExitCode) {
    $argList = @('--p6-health', '--self-test-out', ('"' + $Output + '"'))
    $p = Start-Process -FilePath $Exe -ArgumentList $argList -PassThru
    try {
        if (!$p.WaitForExit(10000)) {
            throw 'The diagnostic entry point did not return.'
        }
        if ($p.ExitCode -ne $ExitCode) {
            throw ('Unexpected health status ' + $p.ExitCode)
        }
    } finally {
        $p.Dispose()
    }
    return ConvertFrom-Json ([IO.File]::ReadAllText($Output))
}
try {
    $exe = Join-Path $fixture 'KritikaLauncher.exe'
    [IO.File]::Copy($source.FullName, $exe)
    $p6 = Join-Path $fixture 'profiles/p6'
    $null = [IO.Directory]::CreateDirectory($p6)
    $repo = Split-Path -Parent $PSScriptRoot
    foreach ($p in @(Get-ChildItem -LiteralPath (Join-Path $repo 'kritika_test/profiles/p6') -Filter '*.xml')) {
        [IO.File]::Copy($p.FullName, (Join-Path $p6 $p.Name))
    }
    $pe = New-Object byte[] 128
    $pe[0] = 0x4d
    $pe[1] = 0x5a
    $pe[60] = 64
    $pe[64] = 0x50
    $pe[65] = 0x45
    $pe[68] = 0x4c
    $pe[69] = 1
    $pe[84] = 40
    $pe[86] = 32
    $pe[88] = 0x0b
    $pe[89] = 1
    # A temporary header-only input. Neither this file nor inert DLL markers is ever executed or loaded.
    [IO.File]::WriteAllBytes((Join-Path $fixture 'JFZR.exe'), $pe)
    foreach ($release in @('PhysXCore.dll', 'PhysXLoader.dll', 'PhysXCooking.dll', 'NxCharacter.dll')) {
        [IO.File]::WriteAllBytes((Join-Path $fixture $release), [byte[]]@(10, 20, 30))
    }
    [IO.File]::WriteAllBytes((Join-Path $fixture 'PhysXCore_CHECKED.dll'), [byte[]]@(1))
    $opt = Join-Path $fixture 'option.xml'
    $system = Join-Path $fixture 'systemconfig.xml'
    [IO.File]::WriteAllText($opt, 'fixture player settings')
    [IO.File]::WriteAllText($system, 'fixture local config')
    $one = Call-Health $exe (Join-Path $fixture 'healthy.json') 0
    if (!$one.p6_health -or !$one.physx_release_complete -or !$one.physx_checked_coexists -or
    !$one.client_large_address_aware -or $one.installed_p6_profiles.Count -ne 4 -or
    $one.physx_modules.Count -ne 4 -or @($one.physx_modules | Where-Object {
        $_.release_bytes -ne 3
    }).Count) {
        throw 'Healthy inputs were not reflected in diagnostic output.'
    }
    [IO.File]::Delete((Join-Path $fixture 'PhysXLoader.dll'))
    [IO.File]::WriteAllBytes((Join-Path $fixture 'NxCharacter.dll'), [byte[]]@())
    [IO.File]::Delete((Join-Path $fixture 'JFZR.exe'))
    $two = Call-Health $exe (Join-Path $fixture 'missing.json') 7
    $missing = @($two.physx_modules | Where-Object {
        $_.name -eq 'PhysXLoader.dll'
    })[0]
    $zero = @($two.physx_modules | Where-Object {
        $_.name -eq 'NxCharacter.dll'
    })[0]
    if ($two.physx_release_complete -or $null -ne $two.client_large_address_aware -or
    $missing.release_exists -or $null -ne $missing.release_bytes -or !$zero.release_exists -or
    $null -eq $zero.release_bytes -or $zero.release_bytes -ne 0) {
        throw 'Missing and zero-length library results were not kept distinct.'
    }
    if ([IO.File]::ReadAllText($opt) -cne 'fixture player settings' -or
    [IO.File]::ReadAllText($system) -cne 'fixture local config') {
        throw 'Health mutated player settings.'
    }
    Write-Output ('PASS: actual launcher health command, LAA and unknown PE, four ' + `
        'profiles, four modules, no configuration writes.')
} finally {
    if ([IO.Directory]::Exists($fixture)) {
        [IO.Directory]::Delete($fixture, $true)
    }
}
