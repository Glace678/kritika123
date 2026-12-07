[CmdletBinding()]
param()
$ErrorActionPreference='Stop'
$repo=Split-Path -Parent $PSScriptRoot
$root=Join-Path ([IO.Path]::GetTempPath()) ('kritika-overlay-test-'+[Guid]::NewGuid().ToString('N'))
function Verify($Condition,[string]$Message) { if (!$Condition) { throw $Message } }
function Write-Test([string]$p,[string]$s) { $null=[IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($p)); [IO.File]::WriteAllText($p,$s) }
function Must-Fail([scriptblock]$cmd) { $failed=$false; try { & $cmd | Out-Null } catch {$failed=$true}; Verify $failed 'Expected a safe refusal.' }
try {
 $game = Join-Path $root 'game'; $dir=Join-Path $game 'kritika_test'
 $account=Join-Path $dir 'systemconfig.xml'
 $cfg='<config><publisher_tencent><accountid value="fixture-account"/></publisher_tencent><autologin><id value="fixture-login"/><password value="fixture-placeholder"/></autologin></config>'
 Write-Test $account $cfg
 $blankGame=Join-Path $root 'clean-install'
 $null=[IO.Directory]::CreateDirectory($blankGame)
 & (Join-Path $repo 'apply-to-local.ps1') -GameRoot $blankGame | Out-Null
 [xml]$clean=[IO.File]::ReadAllText((Join-Path $blankGame 'kritika_test/systemconfig.xml'))
 Verify ($clean.config.publisher_tencent.accountid.value -ceq '' -and $clean.config.autologin.id.value -ceq '' -and $clean.config.autologin.password.value -ceq '') 'Fresh install must not copy legacy login fields'
 $before=(Get-FileHash $account).Hash
 & (Join-Path $repo 'apply-to-local.ps1') -GameRoot $game -DryRun | Out-Null
 Verify (!(Test-Path (Join-Path $game 'overlay-backups'))) 'DryRun wrote to disk'
 & (Join-Path $repo 'apply-to-local.ps1') -GameRoot $game | Out-Null
 $file=Get-ChildItem (Join-Path $game 'overlay-backups') -Recurse -File -Filter manifest.json | Select-Object -First 1
 Verify ($null -ne $file) 'Missing manifest'
 $bdir=$file.DirectoryName; [xml]$installed=[IO.File]::ReadAllText($account)
 Verify ($installed.config.publisher_tencent.accountid.value -eq 'fixture-account' -and $installed.config.autologin.id.value -eq 'fixture-login' -and $installed.config.autologin.password.value -eq 'fixture-placeholder') 'Local login changed'
 Verify ($installed.config.logging.uilogenable.value -eq 'false') 'Production UI logging was not disabled'
 $added=Join-Path $dir 'set-resolution.ps1'
 Verify ([IO.File]::Exists($added)) 'Missing installed script'
 & (Join-Path $repo 'rollback-local.ps1') -BackupDir $bdir -GameRoot $game -DryRun | Out-Null
 Verify ([IO.File]::Exists($added)) 'Dry rollback wrote to disk'
 $old=[IO.File]::ReadAllBytes($added); [IO.File]::AppendAllText($added,'# user-edit'); Must-Fail { & (Join-Path $repo 'rollback-local.ps1') -BackupDir $bdir -GameRoot $game }
 Verify ([IO.File]::ReadAllText($added).EndsWith('# user-edit')) 'Rollback destroyed later edit'
 [IO.File]::WriteAllBytes($added,$old)
 & (Join-Path $repo 'rollback-local.ps1') -BackupDir $bdir -GameRoot $game | Out-Null
 Verify ((Get-FileHash $account).Hash -eq $before -and ![IO.File]::Exists($added)) 'Rollback not lossless'
 & (Join-Path $repo 'rollback-local.ps1') -BackupDir $bdir -GameRoot $game | Out-Null
 $option=Join-Path $dir 'option.xml'
 $struct='<allm><Option type="Option"><Audio/><Unrelated value="unchanged"/><!--'+('settings' * 15500)+'--></Option></allm>'
 [IO.File]::WriteAllText($option,$struct,[Text.Encoding]::Unicode)
 $repair=Join-Path $repo 'kritika_test/set-resolution.ps1'; $large=(Get-FileHash $option).Hash
 & $repair -Option $option -Width 1280 -Height 720 -DryRun | Out-Null
 Verify ((Get-FileHash $option).Hash -eq $large) 'Dry repair wrote to disk'
 & $repair -Option $option -Width 1280 -Height 720 | Out-Null
 $bytes=[IO.File]::ReadAllBytes($option); [xml]$x=[IO.File]::ReadAllText($option)
 Verify ($bytes[0] -eq 255 -and $bytes[1] -eq 254 -and $x.allm.Option.Unrelated.value -eq 'unchanged') 'Encoding/unrelated XML lost'
 Verify ($x.allm.Option.Resolution.value -eq '(1280, 720 )' -and $x.allm.Option.ScreenMode.value -eq '0') 'Missing native display options'
 $stable=(Get-FileHash $option).Hash; & $repair -Option $option -Width 1280 -Height 720 | Out-Null
 Verify ((Get-FileHash $option).Hash -eq $stable) 'Repeated repair changed bytes'
 Write-Test $option '<allm><Option/><Option/></allm>'
 Must-Fail { & $repair -Option $option -Width 1280 -Height 720 }
 Write-Test (Join-Path $dir 'option.sm1.bak') '<allm><Option><BackupMarker/></Option></allm>'
 & $repair -Option $option -Width 1024 -Height 768 | Out-Null
 Verify ([IO.File]::ReadAllText($option).Contains('BackupMarker')) 'Local backup recovery failed'
 Write-Output 'PASS: read-only preview, checked install, local login preservation, rollback conflict guard, exact rollback, new-file cleanup, idempotence, 240+ KiB UTF-16 option repair, invalid XML and fallback.'
} finally {
 if ([IO.Directory]::Exists($root)) { [IO.Directory]::Delete($root,$true) }
}
