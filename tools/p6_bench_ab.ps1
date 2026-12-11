[CmdletBinding()]
param([string]$GameRoot,[string]$PresentMonExe,[string]$Destination,
      [ValidateRange(1,20)][int]$Pairs=5,
      [ValidateSet('flagship-144hz-rtx','esports-240hz-lowlatency','balanced-120hz-physx','handheld-60hz-eco')]
      [string]$Profile='flagship-144hz-rtx',[switch]$SelfTest)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
if ($SelfTest) {& (Join-Path $PSScriptRoot 'bench-client-perf.ps1') -SelfTest; return}
if (!$GameRoot -or !$PresentMonExe -or !$Destination) {throw 'Supply -GameRoot, -PresentMonExe and a fresh -Destination.'}
& (Join-Path $PSScriptRoot 'bench-client-perf.ps1') -GameRoot $GameRoot -PresentMonExe $PresentMonExe -Destination $Destination -Pairs $Pairs -Profile $Profile
& python (Join-Path $PSScriptRoot 'p6_physx_sim_audit.py') --out (Join-Path $Destination 'physics-model.json')
if ($LASTEXITCODE -ne 0) {throw 'Physics consistency model did not pass. Its output is not measured FPS.'}
