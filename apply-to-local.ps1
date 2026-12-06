param(
  [string]$GameRoot = "E:\疾风之刃",
  [switch]$DryRun
)
$ErrorActionPreference = "Stop"
$RepoRoot = $PSScriptRoot
$Stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$BackupRoot = Join-Path $GameRoot "overlay-backups\$Stamp"

foreach ($Mapping in @(
  @{ Src = Join-Path $RepoRoot "kritika_test"; Dst = Join-Path $GameRoot "kritika_test"; Name = "kritika_test" },
  @{ Src = Join-Path $RepoRoot "Resource";     Dst = Join-Path $GameRoot "Resource";     Name = "Resource" }
)) {
  if (-not (Test-Path -LiteralPath $Mapping.Src)) { continue }
  Get-ChildItem -LiteralPath $Mapping.Src -Recurse -File | Where-Object { $_.Name -ne ".gitkeep" } | ForEach-Object {
    $Rel = $_.FullName.Substring($Mapping.Src.Length).TrimStart('\', '/')
    $Target = Join-Path $Mapping.Dst $Rel
    if ($DryRun) {
      Write-Host "[DRY-RUN] $($Mapping.Name)\$Rel -> $Target"
    } else {
      if (Test-Path -LiteralPath $Target) {
        $Bak = Join-Path (Join-Path $BackupRoot $Mapping.Name) $Rel
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $Bak) | Out-Null
        Copy-Item -LiteralPath $Target -Destination $Bak -Force
      }
      New-Item -ItemType Directory -Force -Path (Split-Path -Parent $Target) | Out-Null
      Copy-Item -LiteralPath $_.FullName -Destination $Target -Force
      Write-Host "[APPLIED] $($Mapping.Name)\$Rel"
    }
  }
}
if (-not $DryRun) {
  Write-Host "Done. Previous files backed up at: $BackupRoot"
}
