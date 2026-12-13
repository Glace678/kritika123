[CmdletBinding()]
param(
[ValidateSet('Test', 'Install', 'Rollback', 'BuildLayers', 'ApplyLayers', 'UndoLayers', 'FXC', 'CSC')]
[string]$Action = 'Test',
[string]$GameRoot, [string]$BackupDir, [string]$Kit, [string]$Bundle, [string]$ResourceRoot,
[string]$MapRoot, [string]$ShaderRoot, [string]$FxcExe = 'fxc.exe', [string]$Output,
[ValidateSet('gpu-max', 'intel-eco')][string]$Tier = 'intel-eco',
[ValidateSet('sunny-crisp', 'golden-dusk', 'rainstorm-wet', 'neon-night')][string]$Weather = 'sunny-crisp'
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
function Required([string[]]$Values) {
    foreach ($v in $Values) {
        if ([string]::IsNullOrWhiteSpace($v)) {
            throw 'Missing an explicit path for this action.'
        }
    }
}
function Python-Step([object[]]$Arguments) {
    & python @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw 'Overlay tool refused the requested change.'
    }
}
if ($Action -eq 'Test') {
    & (Join-Path $PSScriptRoot 'test-overlay.ps1')
    & (Join-Path $PSScriptRoot 'p9_bench_thermal_ab.ps1') -SelfTest
    return
}
if ($Action -eq 'BuildLayers') {
    Required @($Kit, $Bundle)
    Python-Step @((Join-Path $PSScriptRoot 'p9_turbo_v4_compiler.py'), 'build', $Kit, $Bundle,
    '--tier', $Tier, '--weather', $Weather)
    return
}
if ($Action -eq 'ApplyLayers' -or $Action -eq 'UndoLayers') {
    Required @($Bundle, $BackupDir, $ResourceRoot, $MapRoot, $ShaderRoot)
    $op = 'apply'
    if ($Action -eq 'UndoLayers') {
        $op = 'rollback'
    }
    Python-Step @((Join-Path $PSScriptRoot 'p9_layers.py'), $op, $Bundle, $BackupDir, $ResourceRoot, $MapRoot, `
        $ShaderRoot)
    return
}
if ($Action -eq 'Install' -or $Action -eq 'Rollback') {
    Required @($GameRoot)
    $run = @{
        GameRoot = $GameRoot
    }
    $file = 'apply-to-local.ps1'
    if ($Action -eq 'Rollback') {
        Required @($BackupDir)
        $run['BackupDir'] = $BackupDir
        $file = 'rollback-local.ps1'
    }
    & (Join-Path $repo $file) @run -DryRun
    & (Join-Path $repo $file) @run
    return
}
if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    throw 'Windows compiler required'
}
if ($Action -eq 'CSC') {
    Required @($GameRoot)
    & (Join-Path $GameRoot 'kritika_test/tools/build-native-launcher.ps1')
    return
}
Required @($ShaderRoot, $Output)
if (Test-Path -LiteralPath $Output) {
    throw 'Choose a fresh compiler output directory.'
}
$include = Join-Path $ShaderRoot 'Include'
foreach ($file in @('Common.fx', 'Fog.fx', 'GlobalParameters.fx')) {
    if (!(Test-Path -LiteralPath (Join-Path $include $file) -PathType Leaf)) {
        throw "Stock include missing: $file"
    }
}
$fxc = (Get-Command $FxcExe -CommandType Application -ErrorAction Stop).Source
foreach ($flavour in @('gpu-max', 'intel-eco')) {
    $dest = Join-Path $Output $flavour
    $pack = Join-Path $Output ($flavour + '-source')
    Python-Step @((Join-Path $PSScriptRoot 'p9_shader_packager.py'), $ShaderRoot, $pack, '--tier', $flavour)
    [void][IO.Directory]::CreateDirectory($dest)
    Copy-Item -LiteralPath $include -Destination (Join-Path $dest 'Include') -Recurse
    $units = (Get-Content -LiteralPath (Join-Path $pack 'manifest.json') -Raw | ConvertFrom-Json).files
    if ($units.Count -ne 9) {
        throw 'Expected nine verified shader sources, including both Mesh/Code snippets.'
    }
    foreach ($entry in $units) {
        $target = Join-Path $dest $entry.path
        [void][IO.Directory]::CreateDirectory((Split-Path -Parent $target))
        Copy-Item -LiteralPath (Join-Path (Join-Path $pack 'files') $entry.path) -Destination $target -Force
    }
    # Include and Mesh snippets are not standalone effects; FXAA embeds the FXAA include.
    foreach ($rel in @('Water/Water.fx', 'Water/Wave.fx', 'HDR/BloomCopy.fx', 'HDR/BloomBlend.fx',
    'Glow/BackGlowRender.fx', 'Misc/FXAA.fx', 'Misc/FXAAWithAlpha.fx')) {
        $fx = Join-Path $dest $rel
        if (!(Test-Path -LiteralPath $fx)) {
            [void][IO.Directory]::CreateDirectory((Split-Path -Parent $fx))
            Copy-Item -LiteralPath (Join-Path $ShaderRoot $rel) -Destination $fx
        }
        $bytecode = [IO.Path]::ChangeExtension($fx, '.fxc')
        & $fxc /nologo /T fx_2_0 /I (Join-Path $dest 'Include') /Fo $bytecode /Fc ($fx + '.asm') $fx
        if ($LASTEXITCODE -ne 0 -or !(Test-Path -LiteralPath $bytecode -PathType Leaf)) {
            throw "FXC failed: $fx"
        }
        if ((Get-Item -LiteralPath $bytecode).Length -eq 0) {
            throw "Empty bytecode: $fx"
        }
    }
}
Write-Output 'PASS: effects compiled; mesh includes still require material binding. No driver run is implied.'
