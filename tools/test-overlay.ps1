# 【职责】以本机合成目录复核普通安装和恢复账本、路径及文本编码。
# 【入口】默认完整已有回归；JournalOnly 只跑独立小型正常安装及恢复。
# 【不变量】所有测试源和目标在自有新临时目录，不接触真实游戏、原件或用户账号。
# 【复核】保持原入口，原始字节、拒绝边界和恢复前后对照。
[CmdletBinding()]
param([switch]$JournalOnly)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$root = Join-Path ([IO.Path]::GetTempPath()) ('kritika-overlay-test-' + [Guid]::NewGuid().ToString('N'))
function Verify($Condition, [string]$Message) {
    if (!$Condition) {
        throw $Message
    }
}
function Write-Test([string]$p, [string]$s) {
    $null = [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($p))
    [IO.File]::WriteAllText($p, $s)
}
function Must-Fail([scriptblock]$cmd) {
    $failed = $false
    try {
        & $cmd | Out-Null
    } catch {
        $failed = $true
    }
    Verify $failed 'Expected a safe refusal.'
}
function New-JournalFixture([string]$Source, [string]$Work) {
    $overlay = Join-Path $Work 'journal-overlay'
    $game = Join-Path $Work 'journal-game'
    $null = [IO.Directory]::CreateDirectory((Join-Path $overlay 'tools'))
    $null = [IO.Directory]::CreateDirectory($game)
    foreach ($relative in @('apply-to-local.ps1', 'rollback-local.ps1', 'tools/overlay-common.ps1')) {
        Copy-Item -LiteralPath (Join-Path $Source $relative) -Destination (Join-Path $overlay $relative)
    }
    $config = ('<config><publisher_tencent><accountid value=""/></publisher_tencent>' +
        '<autologin><id value=""/><password value=""/></autologin></config>')
    Write-Test (Join-Path $overlay 'tools/templates/systemconfig.xml') $config
    Write-Test (Join-Path $overlay 'kritika_test/systemconfig.xml') 'synthetic legacy file, never install'
    Write-Test (Join-Path $overlay 'kritika_test/owned.txt') 'new owned bytes'
    Write-Test (Join-Path $overlay 'Resource/Owned/new.txt') 'new resource'
    $entries = [ordered]@{
        'Resource/Owned/new.txt' = 'Resource/Owned/new.txt'
        'kritika_test/owned.txt' = 'kritika_test/owned.txt'
        'kritika_test/systemconfig.xml' = 'tools/templates/systemconfig.xml'
    }
    $lines = foreach ($relative in $entries.Keys) {
        $sha = (Get-FileHash -LiteralPath (Join-Path $overlay $entries[$relative])).Hash.ToLowerInvariant()
        "$sha  $relative"
    }
    [IO.File]::WriteAllLines((Join-Path $overlay 'overlay.sha256'), [string[]]$lines)
    $localConfig = $config.Replace('value=""', 'value="synthetic"')
    $local = Join-Path $game 'kritika_test/owned.txt'
    $record = Join-Path $game 'kritika_test/systemconfig.xml'
    $keep = Join-Path $game 'Resource/keep.txt'
    Write-Test $local 'old owned bytes'
    Write-Test $record $localConfig
    Write-Test $keep 'unrelated local file'
    return [pscustomobject]@{
        Overlay = $overlay
        Game = $game
        Local = $local
        Record = $record
        Keep = $keep
        NewFile = (Join-Path $game 'Resource/Owned/new.txt')
        Before = (Get-FileHash -LiteralPath $local).Hash
        ConfigBefore = (Get-FileHash -LiteralPath $record).Hash
    }
}

function Test-JournalConflicts($Fixture, [string]$Rollback, [string]$Backup, [string]$Manifest) {
    $game = $Fixture.Game
    $installed = [IO.File]::ReadAllBytes($Fixture.Local)
    $newSha = (Get-FileHash -LiteralPath $Fixture.NewFile).Hash
    [IO.File]::AppendAllText($Fixture.Local, 'later local edit')
    Must-Fail { & $Rollback -GameRoot $game -BackupDir $Backup }
    Verify ([IO.File]::ReadAllText($Fixture.Local).EndsWith('later local edit')) 'Local edit lost.'
    Verify ((Get-FileHash -LiteralPath $Fixture.NewFile).Hash -ceq $newSha) 'Conflict partially restored files.'
    [IO.File]::WriteAllBytes($Fixture.Local, $installed)
    $oldCopy = Join-Path $Backup 'original/kritika_test/owned.txt'
    $oldBytes = [IO.File]::ReadAllBytes($oldCopy)
    [IO.File]::AppendAllText($oldCopy, 'damaged synthetic copy')
    Must-Fail { & $Rollback -GameRoot $game -BackupDir $Backup }
    Verify ((Get-FileHash -LiteralPath $Fixture.NewFile).Hash -ceq $newSha) 'Damaged backup partially restored.'
    [IO.File]::WriteAllBytes($oldCopy, $oldBytes)
    $manifestBytes = [IO.File]::ReadAllBytes($Manifest)
    $journal = Get-Content -Raw -LiteralPath $Manifest | ConvertFrom-Json
    $journal.createdDirectories += 'Resource/Unrelated'
    [IO.File]::WriteAllText($Manifest, ($journal | ConvertTo-Json -Depth 5))
    Must-Fail { & $Rollback -GameRoot $game -BackupDir $Backup }
    Verify ((Get-FileHash -LiteralPath $Fixture.NewFile).Hash -ceq $newSha) 'Invalid directory partially restored.'
    [IO.File]::WriteAllBytes($Manifest, $manifestBytes)
}

function Test-JournalOnly([string]$Source, [string]$Work) {
    $fixture = New-JournalFixture $Source $Work
    $game = $fixture.Game
    $apply = Join-Path $fixture.Overlay 'apply-to-local.ps1'
    $rollback = Join-Path $fixture.Overlay 'rollback-local.ps1'
    & $apply -GameRoot $game -DryRun | Out-Null
    Verify (!(Test-Path (Join-Path $game 'overlay-backups'))) 'Dry preview wrote.'
    & $apply -GameRoot $game | Out-Null
    $file = @(Get-ChildItem (Join-Path $game 'overlay-backups') -Recurse -File -Filter 'manifest.json')
    Verify ($file.Count -eq 1) 'Expected exactly one journal.'
    $manifest = $file[0].FullName
    $backup = $file[0].DirectoryName
    $journal = Get-Content -Raw -LiteralPath $manifest | ConvertFrom-Json
    Verify ($journal.state -eq 'installed' -and $journal.files.Count -eq 3) 'Invalid installed journal.'
    Verify ($journal.createdDirectories.Count -eq 1 -and
        $journal.createdDirectories[0] -eq 'Resource/Owned') 'Wrong new parents.'
    Verify ([IO.File]::ReadAllText($fixture.Local) -ceq 'new owned bytes') 'Expected installed bytes.'
    Verify ([IO.File]::ReadAllText($fixture.Record).Contains('value="synthetic"')) 'Synthetic marker lost.'
    & $rollback -GameRoot $game -BackupDir $backup -DryRun | Out-Null
    Verify ([IO.File]::Exists($fixture.NewFile)) 'Dry rollback wrote.'
    Test-JournalConflicts $fixture $rollback $backup $manifest
    & $rollback -GameRoot $game -BackupDir $backup | Out-Null
    Verify ((Get-FileHash -LiteralPath $fixture.Local).Hash -ceq $fixture.Before) 'Original file lost.'
    Verify ((Get-FileHash -LiteralPath $fixture.Record).Hash -ceq $fixture.ConfigBefore) 'Original config lost.'
    Verify (![IO.Directory]::Exists((Join-Path $game 'Resource/Owned'))) 'New empty directory retained.'
    Verify ([IO.File]::ReadAllText($fixture.Keep) -ceq 'unrelated local file') 'User file changed.'
    & $rollback -GameRoot $game -BackupDir $backup | Out-Null
    $sourcePath = Join-Path $fixture.Overlay 'kritika_test/owned.txt'
    [IO.File]::AppendAllText($sourcePath, 'synthetic corruption')
    Must-Fail { & $apply -GameRoot $game -DryRun }
    Write-Output ('PASS ordinary overlay journal exact install, three refusals, ' +
        'dry-run and rollback, checksum rejection.')
}

# These checks also run on Windows PowerShell 5.1; use its parser when hosted there.
function Test-ScriptBytes([string]$Tree) {
    $scripts = @(Get-ChildItem -LiteralPath $Tree -Recurse -File -Filter '*.ps1')
    Verify ($scripts.Count -gt 0) 'No PowerShell scripts found.'
    foreach ($f in $scripts) {
        $b = [IO.File]::ReadAllBytes($f.FullName)
        Verify ($b.Length -ge 3 -and $b[0] -eq 239 -and $b[1] -eq 187 -and `
            $b[2] -eq 191) ('Missing UTF-8 BOM: ' + $f.Name)
        $utf = New-Object Text.UTF8Encoding($false, $true)
        $s = $utf.GetString($b, 3, $b.Length - 3)
        Verify ($s -notmatch '(?<!\r)\n|\r(?!\n)') ('Non-CRLF script: ' + $f.Name)
        $tokens = $null
        $problems = $null
        $ast = [Management.Automation.Language.Parser]::ParseFile($f.FullName, [ref]$tokens, [ref]$problems)
        Verify ($problems.Count -eq 0) ('Parse failure: ' + $f.Name)
        # A PS7 host also accepts syntax that the 5.1 parser rejects. Inspect actual tokens/ASTs,
        # not text (question marks can legitimately appear in regexes, comments and strings).
        $modern = @($tokens | Where-Object {
            @('QuestionQuestion', 'QuestionQuestionEquals', 'QuestionDot', 'QuestionLBracket', 'AndAnd', `
                'OrOr') -contains $_.Kind.ToString()
        })
        Verify ($modern.Count -eq 0) ('Unsupported Windows PowerShell 5.1 token: ' + $f.Name)
        $ternary = $ast.Find({
            param($node) $node.GetType().Name -eq 'TernaryExpressionAst'
        }, $true)
        Verify ($null -eq $ternary) ('Unsupported ternary expression: ' + $f.Name)
    }
    foreach ($f in @(Get-ChildItem -LiteralPath $Tree -Recurse -File -Filter '*.cmd')) {
        $bytes = [IO.File]::ReadAllBytes($f.FullName)
        Verify (@($bytes | Where-Object {
            $_ -gt 127
        }).Count -eq 0) ('Non-ASCII batch: ' + $f.Name)
        $s = [Text.Encoding]::ASCII.GetString($bytes)
        Verify ($s.Contains("`r`n") -and $s -notmatch '(?<!\r)\n|\r(?!\n)') ('Non-CRLF batch: ' + $f.Name)
    }
    return $scripts.Count
}
function Test-FreshCheckout([string]$Source, [string]$Work) {
    $checkout = Join-Path $Work 'git-autocrlf-true'
    $null = [IO.Directory]::CreateDirectory($Work)
    & git -c core.autocrlf=true clone --quiet --no-local --config core.autocrlf=true -- $Source $checkout
    if ($LASTEXITCODE -ne 0) {
        throw 'Fresh Git checkout failed.'
    }
    $configured = (& git -C $checkout config --get core.autocrlf)
    Verify ($LASTEXITCODE -eq 0 -and $configured -eq 'true') 'Fresh checkout has no autocrlf=true.'
    $n = Test-ScriptBytes $checkout
    $doctor = Join-Path $checkout 'kritika_test/diagnose-local-env.ps1'
    $doctorResult = (& $doctor -SelfTest -Json) | ConvertFrom-Json
    Verify ($doctorResult.self_test -eq $true -and $doctorResult.ok) 'Fresh checkout doctor fixture failed.'
    $fixture = Join-Path $Work 'fresh-fixture'
    $null = [IO.Directory]::CreateDirectory($fixture)
    $record = Join-Path $fixture 'kritika_test/systemconfig.xml'
    Write-Test $record '<config><autologin><id value="synthetic"/></autologin></config>'
    $before = (Get-FileHash -LiteralPath $record -Algorithm SHA256).Hash
    $priorPatch = Join-Path $fixture 'kritika_test/PatchConfig.ini'
    [IO.File]::WriteAllBytes($priorPatch, [byte[]](255, 254, 91, 0, 93, 0, 13, 0, 10, 0))
    $priorPatchHash = (Get-FileHash -LiteralPath $priorPatch).Hash
    $apply = Join-Path $checkout 'apply-to-local.ps1'
    & $apply -GameRoot $fixture -DryRun | Out-Null
    & $apply -GameRoot $fixture | Out-Null
    $file = @(Get-ChildItem -LiteralPath (Join-Path $fixture 'overlay-backups') -Recurse -File `
        -Filter 'manifest.json')
    Verify ($file.Count -eq 1) 'Clean checkout failed to create exactly one journal.'
    $patchBytes = [IO.File]::ReadAllBytes($priorPatch)
    Verify ($patchBytes.Length -gt 2 -and $patchBytes[0] -eq 255 -and $patchBytes[1] -eq 254) `
        'Installed patch config lost UTF-16LE BOM.'
    & (Join-Path $checkout 'rollback-local.ps1') -GameRoot $fixture -BackupDir $file[0].DirectoryName | Out-Null
    Verify ((Get-FileHash -LiteralPath $record -Algorithm SHA256).Hash -ceq $before) `
        'Fresh checkout rollback lost original bytes.'
    Verify ((Get-FileHash -LiteralPath $priorPatch).Hash -ceq $priorPatchHash) `
        'Patch config did not roll back byte-for-byte.'
    foreach ($restored in @('kritika_test/diagnose-local-env.ps1', 'kritika_test/offline-display.ps1', `
        'Resource/Common/Script/Formula/GetDisassembleFee.lua', 'kritika_test/profiles/balanced-144hz.xml', `
            'kritika_test/tools/build-native-launcher.ps1')) {
        Verify (![IO.File]::Exists((Join-Path $fixture $restored))) ('Fresh rollback left ' + $restored)
    }
    Verify (![IO.File]::Exists((Join-Path $fixture 'kritika_test/start-local-game.ps1'))) `
        'Fresh rollback left an installed file.'
    # Deliberate fixture-only corruption verifies that checksum enforcement was not weakened.
    $template = Join-Path $checkout 'tools/templates/systemconfig.xml'
    [IO.File]::AppendAllText($template, '<!--synthetic-corruption-->')
    Must-Fail {
        & $apply -GameRoot $fixture -DryRun
    }
    Write-Output ("PASS: fresh autocrlf=true checkout, " + $n + `
        " BOM/CRLF scripts parsed, install, exact rollback, checksum rejection.")
}
try {
    if ($JournalOnly) {
        Test-JournalOnly $repo $root
        return
    }
    $null = Test-ScriptBytes $repo
    # If 5.1 is installed, ask that exact runtime to parse every script in addition
    # to our current-host AST/token checks. Never call a different executable on PATH.
    $native = 'unavailable'
    if ([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT) {
        $winps = Join-Path $env:SystemRoot 'System32/WindowsPowerShell/v1.0/powershell.exe'
        if (!(Test-Path -LiteralPath $winps -PathType Leaf)) {
            throw 'Windows PowerShell 5.1 parser unavailable.'
        }
        $parse = ('if ($PSVersionTable.PSVersion.Major -ne 5 -or ' + `
            '$PSVersionTable.PSVersion.Minor -ne 1) {exit 1}; foreach ($f in ' + `
            'Get-ChildItem -LiteralPath . -Filter *.ps1 -Recurse -File) ' + `
            '{$t=$null;$e=$null;$null=[Management.Automation.Language.Parser]' + `
            '::ParseFile($f.FullName,[ref]$t,[ref]$e);if($e.Count){exit ' + `
            '2}};exit 0')
        Push-Location -LiteralPath $repo
        try {
            & $winps -NoProfile -NonInteractive -EncodedCommand `
                ([Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($parse)))
            if ($LASTEXITCODE -ne 0) {
                throw 'Native 5.1 AST parse failed.'
            }
        }
        finally {
            Pop-Location
        }
        $native = 'passed'
    }
    Write-Output ('Native Windows PowerShell 5.1 AST: ' + $native)
    Test-FreshCheckout $repo $root
    $game = Join-Path $root 'game'
    $dir = Join-Path $game 'kritika_test'
    $account = Join-Path $dir 'systemconfig.xml'
    $cfg = ('<config><publisher_tencent><accountid ' + `
        'value="fixture-account"/></publisher_tencent><autologin><id ' + `
        'value="fixture-login"/><password ' + `
        'value="fixture-placeholder"/></autologin></config>')
    Write-Test $account $cfg
    $blankGame = Join-Path $root 'clean-install'
    $null = [IO.Directory]::CreateDirectory($blankGame)
    & (Join-Path $repo 'apply-to-local.ps1') -GameRoot $blankGame | Out-Null
    [xml]$clean = [IO.File]::ReadAllText((Join-Path $blankGame 'kritika_test/systemconfig.xml'))
    Verify ($clean.config.publisher_tencent.accountid.value -ceq '' -and $clean.config.autologin.id.value -ceq `
        '' -and $clean.config.autologin.password.value -ceq '') 'Fresh install must not copy legacy login fields'
    $before = (Get-FileHash $account).Hash
    & (Join-Path $repo 'apply-to-local.ps1') -GameRoot $game -DryRun | Out-Null
    Verify (!(Test-Path (Join-Path $game 'overlay-backups'))) 'DryRun wrote to disk'
    & (Join-Path $repo 'apply-to-local.ps1') -GameRoot $game | Out-Null
    $file = Get-ChildItem (Join-Path $game 'overlay-backups') -Recurse -File -Filter manifest.json | Select-Object -First 1
    Verify ($null -ne $file) 'Missing manifest'
    foreach ($profile in @('balanced-144hz', 'ultra-144hz', 'low-latency-physx')) {
        $profileFile = Join-Path $dir ('profiles/' + $profile + '.xml')
        [xml]$pro = [IO.File]::ReadAllText($profileFile)
        Verify ($pro.KritikaProfile.name -eq $profile -and `
            $pro.KritikaProfile.Option.ForegroundMaxFrameRate.value -eq 144) ('Wrong profile: ' + $profile)
    }
    $generated = Join-Path $dir 'fast_overlay_p4/locally-generated-only.txt'
    Write-Test $generated 'not part of the Git installer'
    $localNative = Join-Path $dir 'KritikaLauncher.exe'
    Write-Test $localNative 'synthetic compiled dependency, do not replace'
    $hostExe = (Get-Process -Id $PID).Path
    & $hostExe -NoProfile -NonInteractive -File (Join-Path $repo 'tools/bench-client-perf.ps1') -SelfTest
    Verify ($LASTEXITCODE -eq 0) 'Benchmark fixture failed.'
    $bdir = $file.DirectoryName
    [xml]$installed = [IO.File]::ReadAllText($account)
    Verify ($installed.config.publisher_tencent.accountid.value -eq 'fixture-account' -and `
        $installed.config.autologin.id.value -eq 'fixture-login' -and `
            $installed.config.autologin.password.value -eq 'fixture-placeholder') 'Local login changed'
    Verify ($installed.config.logging.uilogenable.value -eq 'false' -and `
        $installed.config.logging.debuglogenable.value -eq 'false' -and `
            $installed.config.logging.uidebuglogenable.value -eq 'false') `
                'Production logging switches do not match the validated profile'
    $added = Join-Path $dir 'set-resolution.ps1'
    Verify ([IO.File]::Exists($added)) 'Missing installed script'
    # Exercise actual on-disk endpoint files with the installed doctor without writing to
    # the game or sharing the fixture login. Cold loopback listeners may legitimately fail.
    $doctor = Join-Path $dir 'diagnose-local-env.ps1'
    $beforeFiles = @(Get-ChildItem -LiteralPath $game -Recurse -Force -File | ForEach-Object {
        $_.FullName + ':' + (Get-FileHash -LiteralPath $_.FullName).Hash
    })
    $diagRaw = (& $doctor -GameRoot $game -Json)
    $diag = $diagRaw | ConvertFrom-Json
    foreach ($key in @('WorldList.xml', 'PatchConfig.ini', 'systemconfig.xml')) {
        Verify (@($diag.checks | Where-Object {
            $_.check -eq $key -and $_.status -eq 'pass'
        }).Count -eq 1) ('Local fixture rejected: ' + $key)
    }
    Verify ($diagRaw -notmatch 'fixture-account|fixture-login|fixture-placeholder') 'Doctor exposed a credential.'
    $afterFiles = @(Get-ChildItem -LiteralPath $game -Recurse -Force -File | ForEach-Object {
        $_.FullName + ':' + (Get-FileHash -LiteralPath $_.FullName).Hash
    })
    Verify (!(Compare-Object $beforeFiles $afterFiles)) 'Read-only doctor changed the fixture.'
    $patchFile = Join-Path $dir 'PatchConfig.ini'
    $savedPatch = [IO.File]::ReadAllBytes($patchFile)
    try {
        [IO.File]::WriteAllText($patchFile, ('[World]' + [Environment]::NewLine + 'Current=2' + [Environment]::NewLine + 'Server=https://not-local.invalid'), [Text.Encoding]::Unicode)
        $invalid = (& $doctor -GameRoot $game -Json) | ConvertFrom-Json
        Verify (@($invalid.checks | Where-Object {
            $_.check -eq 'PatchConfig.ini' -and $_.status -eq 'fail'
        }).Count -eq 1) 'Unexpected network endpoint not detected.'
    } finally {
        [IO.File]::WriteAllBytes($patchFile, $savedPatch)
    }

    & (Join-Path $repo 'rollback-local.ps1') -BackupDir $bdir -GameRoot $game -DryRun | Out-Null
    Verify ([IO.File]::Exists($added)) 'Dry rollback wrote to disk'
    $old = [IO.File]::ReadAllBytes($added)
    [IO.File]::AppendAllText($added, '# user-edit')
    Must-Fail {
        & (Join-Path $repo 'rollback-local.ps1') -BackupDir $bdir -GameRoot $game
    }
    Verify ([IO.File]::ReadAllText($added).EndsWith('# user-edit')) 'Rollback destroyed later edit'
    [IO.File]::WriteAllBytes($added, $old)
    & (Join-Path $repo 'rollback-local.ps1') -BackupDir $bdir -GameRoot $game | Out-Null
    Verify ((Get-FileHash $account).Hash -eq $before -and ![IO.File]::Exists($added)) 'Rollback not lossless'
    Verify ([IO.File]::ReadAllText($generated) -ceq 'not part of the Git installer') `
        'Rollback touched generated overlay'
    Verify ([IO.File]::ReadAllText($localNative) -ceq 'synthetic compiled dependency, do not replace') `
        'Rollback touched native binary'
    Verify (![IO.File]::Exists((Join-Path $dir 'profiles/low-latency-physx.xml'))) `
        'Rollback left a Phase 4 profile'
    & (Join-Path $repo 'rollback-local.ps1') -BackupDir $bdir -GameRoot $game | Out-Null
    $option = Join-Path $dir 'option.xml'
    $struct = '<allm><Option type="Option"><Audio/><Unrelated value="unchanged"/><!--' + ('settings' * `
        15500) + '--></Option></allm>'
    [IO.File]::WriteAllText($option, $struct, [Text.Encoding]::Unicode)
    $repair = Join-Path $repo 'kritika_test/set-resolution.ps1'
    $large = (Get-FileHash $option).Hash
    & $repair -Option $option -Width 1280 -Height 720 -DryRun | Out-Null
    Verify ((Get-FileHash $option).Hash -eq $large) 'Dry repair wrote to disk'
    & $repair -Option $option -Width 1280 -Height 720 | Out-Null
    $bytes = [IO.File]::ReadAllBytes($option)
    [xml]$x = [IO.File]::ReadAllText($option)
    Verify ($bytes[0] -eq 255 -and $bytes[1] -eq 254 -and $x.allm.Option.Unrelated.value -eq 'unchanged') `
        'Encoding/unrelated XML lost'
    Verify ($x.allm.Option.Resolution.value -eq '(1280, 720 )' -and $x.allm.Option.ScreenMode.value -eq '0') `
        'Missing native display options'
    $stable = (Get-FileHash $option).Hash
    & $repair -Option $option -Width 1280 -Height 720 | Out-Null
    Verify ((Get-FileHash $option).Hash -eq $stable) 'Repeated repair changed bytes'
    $emptyRecovery = Join-Path $game 'missing-fallback/option.xml'
    Write-Test $emptyRecovery '<allm><Option/><Option/></allm>'
    Must-Fail {
        & $repair -Option $emptyRecovery -Width 1280 -Height 720
    }
    $generatedRecovery = Join-Path $game 'generated-fallback/option.xml'
    Write-Test $generatedRecovery '<allm><Option><GeneratedBackupMarker/></Option></allm>'
    & $repair -Option $generatedRecovery -Width 1280 -Height 720 | Out-Null
    $priorGood = $generatedRecovery + '.before-repair.bak'
    $priorHash = (Get-FileHash -LiteralPath $priorGood).Hash
    Write-Test $generatedRecovery '<allm><Option/><Option/></allm>'
    $brokenHash = (Get-FileHash -LiteralPath $generatedRecovery).Hash
    & $repair -Option $generatedRecovery -Width 1024 -Height 768 -DryRun | Out-Null
    Verify ((Get-FileHash -LiteralPath $generatedRecovery).Hash -ceq $brokenHash) `
        'Recovery dry run changed option.xml.'
    $explicitMissing = Join-Path $game 'generated-fallback/explicit.bak'
    Must-Fail {
        & $repair -Option $generatedRecovery -Fallback $explicitMissing -Width 1024 -Height 768
    }
    & $repair -Option $generatedRecovery -Width 1024 -Height 768 | Out-Null
    Verify ([IO.File]::ReadAllText($generatedRecovery).Contains('GeneratedBackupMarker')) `
        'Generated backup recovery failed.'
    Verify ((Get-FileHash -LiteralPath $priorGood).Hash -ceq $priorHash) `
        'Recovery overwrote its known-good backup.'
    $damaged = @(Get-ChildItem -LiteralPath (Split-Path -Parent $generatedRecovery) `
        -Filter 'option.xml.before-recovery-*.bak')
    Verify ($damaged.Count -eq 1 -and (Get-FileHash -LiteralPath $damaged[0].FullName).Hash -ceq $brokenHash) `
        'Recovery lost the original damaged bytes.'
    Write-Test (Join-Path $dir 'option.sm1.bak') '<allm><Option><BackupMarker/></Option></allm>'
    Write-Test $option '<allm><Option/><Option/></allm>'
    & $repair -Option $option -Width 1024 -Height 768 | Out-Null
    Verify ([IO.File]::ReadAllText($option).Contains('BackupMarker')) 'Local backup recovery failed'
    Write-Output ('PASS: read-only preview, checked install, local login ' + `
        'preservation, rollback conflict guard, exact rollback, new-file ' + `
        'cleanup, idempotence, 240+ KiB UTF-16 option repair, invalid ' + `
        'XML and fallback.')
} finally {
    if ([IO.Directory]::Exists($root)) {
        Get-ChildItem -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue | ForEach-Object {
            $_.Attributes = 'Normal'
        }
        [IO.Directory]::Delete($root, $true)
    }
}

exit 0
