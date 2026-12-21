[CmdletBinding()]
param([string]$GameRoot, [string]$Database, [string]$Fxc, [string]$Work, [string]$ApprovedVisuals, `
    [string]$ParticleHost, [string]$ParticleEntry, [string]$ParticleProfile = "ps_3_0", [switch]$SelfTest)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$repo = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
function Invoke-Checked([string]$Exe, [string[]]$Arguments) {
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw ("Failed (" + $LASTEXITCODE + "): " + $Exe)
    }
}
function Digest([string]$Path) {
    return (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLowerInvariant()
}
foreach ($line in [IO.File]::ReadAllLines((Join-Path $repo 'overlay.sha256'))) {
    if ($line -notmatch '^([0-9a-f]{64})  (.+)$') {
        throw 'Invalid overlay.sha256'
    }
    $wanted = $Matches[1]
    $rel = $Matches[2]
    if ($rel -match '(^/|\\|:|(^|/)\.\.(/|$))') {
        throw 'Unexpected manifest path'
    }
    $sourceRel = if ($rel -ceq 'kritika_test/systemconfig.xml') {
        'tools/templates/systemconfig.xml'
    } else {
        $rel
    }
    if ((Digest (Join-Path $repo $sourceRel)) -cne $wanted) {
        throw ('Overlay hash mismatch: ' + $rel)
    }
}
Invoke-Checked 'python' @((Join-Path $PSScriptRoot 'test_p6_assets.py'))
Invoke-Checked 'python' @((Join-Path $PSScriptRoot 'test_p6_native_mesh.py'))
Invoke-Checked 'python' @((Join-Path $PSScriptRoot 'test_p6_action_windows.py'))
& (Join-Path $PSScriptRoot 'p6_bench_ab.ps1') -SelfTest
if ($SelfTest) {
    Write-Output ('Offline arithmetic, source manifest and reversible asset ' + `
        'fixtures passed. No Windows renderer claim.')
    return
}
if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    throw 'Native CSC/FXC verification requires Windows.'
}
if (!$Work -or [IO.Directory]::Exists($Work)) {
    throw 'Provide a new work directory. Do not use a game or source directory.'
}
if (!$GameRoot -or !$Database -or !$Fxc) {
    throw 'Supply game root, read-only test DB and installed legacy FXC.'
}
$workDir = [IO.Path]::GetFullPath($Work)
$null = [IO.Directory]::CreateDirectory($workDir)
$resource = Join-Path $GameRoot 'Resource'
$csc = Join-Path $env:SystemRoot 'Microsoft.NET/Framework/v4.0.30319/csc.exe'
if (![IO.File]::Exists($Fxc) -or ![IO.File]::Exists($csc)) {
    throw 'Windows FXC or Framework CSC missing.'
}
$launcherDir = Join-Path $repo 'kritika_test/tools'
$sources = @(Get-Content -LiteralPath (Join-Path $launcherDir 'KritikaLauncher.sources') |
    ForEach-Object { Join-Path $launcherDir $_ })
Invoke-Checked $csc (@('/nologo', '/langversion:5', '/platform:x86', '/target:winexe', '/optimize+', `
    '/codepage:65001',
'/r:System.Windows.Forms.dll', '/r:System.Drawing.dll', '/r:System.Xml.dll', '/r:System.Management.dll',
('/out:' + (Join-Path $workDir 'KritikaLauncher.exe'))) + $sources)
& (Join-Path $PSScriptRoot 'test-p6-health.ps1') -LauncherExe (Join-Path $workDir 'KritikaLauncher.exe')
foreach ($stage in @('vs_3_0', 'ps_3_0')) {
    $entry = if ($stage -eq 'vs_3_0') {
        'PreviewVS'
    } else {
        'PreviewPS'
    }
    Invoke-Checked $Fxc @('/nologo', '/T', $stage, '/E', $entry, '/Fo', (Join-Path $workDir ($stage + '.bin')),
    '/Fc', (Join-Path $workDir ($stage + '.asm')), (Join-Path $repo 'config/p6_preview.hlsl'))
}
Invoke-Checked 'python' @((Join-Path $PSScriptRoot 'audit-client-shaders.py'), '--resource-root', $resource, `
    '--fxc', $Fxc, '--output', (Join-Path $workDir 'fxc.json'))
Invoke-Checked 'python' @((Join-Path $PSScriptRoot 'p6_physx_sim_audit.py'), '--out', (Join-Path $workDir `
    'physics.json'))
Invoke-Checked 'python' @((Join-Path $PSScriptRoot 'p6_combat_feel_compiler.py'), '--actions', $resource, `
    '--runtime', $resource,
'--database', $Database, '--out', (Join-Path $workDir 'combat'), '--tags', (Join-Path $workDir `
    'derived-skill-tags.tsv'))
foreach ($preset in @('ultra-clarity', 'esports-144hz', 'cinematic-impact')) {
    $vf = @((Join-Path $PSScriptRoot 'p6_vfx_compiler.py'), 'build', $resource, (Join-Path $workDir $preset), `
        '--preset', $preset)
    if ($ApprovedVisuals) {
        $vf += @('--approved-visuals', $ApprovedVisuals)
    }
    Invoke-Checked 'python' $vf
}
if ($ParticleHost) {
    if (!$ParticleEntry -or !$ApprovedVisuals) {
        throw 'Particle FXC requires a real host entry and reviewed source approval.'
    }
    Invoke-Checked 'python' @((Join-Path $PSScriptRoot 'p6_fxc_overlay_check.py'),
    '--resource-root', $resource, '--bundle', (Join-Path $workDir 'ultra-clarity'),
    '--host', $ParticleHost, '--entry', $ParticleEntry, '--profile', $ParticleProfile, '--fxc', $Fxc,
    '--out', (Join-Path $workDir 'particle-fxc'))
}
Invoke-Checked 'python' @((Join-Path $PSScriptRoot 'p6_skeleton_anim_engine.py'), $resource, '--inventory')
Write-Output 'Complete; original game files were not replaced. Native gameplay/FPS testing is separate.'
