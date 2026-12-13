[CmdletBinding()]
param([ValidateSet('Apply', 'Rollback')][string]$Action = 'Apply',
[ValidateSet('flagship-144hz-rtx', 'esports-240hz-lowlatency', 'balanced-120hz-physx', 'handheld-60hz-eco')]
[string]$Profile = 'flagship-144hz-rtx')
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$homeDir = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$root = [IO.Path]::GetFullPath((Join-Path $homeDir '..'))
$tool = Join-Path $root 'client-overlay-repo/tools/p6_combo.py'
if (![IO.File]::Exists($tool)) {
    throw 'Place the reviewed client repository under client-overlay-repo first.'
}
$argsP = @($tool, $Action.ToLowerInvariant(), '--game-root', $root, '--prepared', (Join-Path $homeDir `
    'p6-staged'), '--profile', $Profile)
& python @argsP
if ($LASTEXITCODE -ne 0) {
    throw 'P6 profile transaction did not complete. See the integrity message above.'
}
