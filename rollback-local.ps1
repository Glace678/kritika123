param(
  [Parameter(Mandatory=$true)][string]$BackupDir,
  [string]$GameRoot = "E:\疾风之刃"
)
$ErrorActionPreference = "Stop"
foreach ($Sub in @("kritika_test", "Resource")) {
  $Src = Join-Path $BackupDir $Sub
  if (-not (Test-Path -LiteralPath $Src)) { continue }
  $Dst = Join-Path $GameRoot $Sub
  Get-ChildItem -LiteralPath $Src -Recurse -File | ForEach-Object {
    $Rel = $_.FullName.Substring($Src.Length).TrimStart('\', '/')
    $Target = Join-Path $Dst $Rel
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $Target) | Out-Null
    Copy-Item -LiteralPath $_.FullName -Destination $Target -Force
    Write-Host "[RESTORED] $Sub\$Rel"
  }
}
Write-Host "Rollback completed from $BackupDir"
