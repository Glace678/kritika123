<#
.SYNOPSIS
    Phase 5 S06 D3D9 HLSL Shader Batch Verifier & FXC Slot Profiler (Windows PowerShell 5.1).

.DESCRIPTION
    Automatically locates official Windows Kits / DirectX SDK fxc.exe on Windows,
    discovers all .fx shader techniques, passes, and vs_2_0/ps_2_0/vs_3_0/ps_3_0
    entrypoints, compiles each entrypoint read-only into temporary assembly/bytecode
    artifacts, parses ALU and Texture instruction slot occupancy plus register/sampler
    bindings, and outputs a deterministic UTF-8 JSON report.

    100% compatible with Windows PowerShell 5.1 (UTF-8 with BOM + CRLF, zero PS7 operators).
    Never fabricates fxc.exe outputs when fxc.exe is absent.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $false)]
    [string]$ShaderRoot = '',

    [Parameter(Mandatory = $false)]
    [string]$FxcPath = '',

    [Parameter(Mandatory = $false)]
    [string]$OutputJson = '',

    [Parameter(Mandatory = $false)]
    [string[]]$IncludeDirs = @(),

    [Parameter(Mandatory = $false)]
    [ValidateSet('Od', 'O0', 'O1', 'O2', 'O3')]
    [string]$OptimizationLevel = 'O3',

    [Parameter(Mandatory = $false)]
    [switch]$AllowStaticOnly,

    [Parameter(Mandatory = $false)]
    [switch]$SelfTest
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Get-FileSha256Hex {
    param([Parameter(Mandatory = $true)][string]$LiteralPath)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $stream = [System.IO.File]::OpenRead($LiteralPath)
    try {
        $hashBytes = $sha.ComputeHash($stream)
        return ([System.BitConverter]::ToString($hashBytes)).Replace('-', '').ToLowerInvariant()
    }
    finally {
        $stream.Dispose()
        $sha.Dispose()
    }
}

function Assert-NoReparsePoint {
    param([Parameter(Mandatory = $true)][string]$LiteralPath)
    $full = [System.IO.Path]::GetFullPath($LiteralPath)
    $cur = $full
    while ($null -ne $cur -and $cur.Length -gt 0) {
        if ([System.IO.File]::Exists($cur) -or [System.IO.Directory]::Exists($cur)) {
            $item = Get-Item -LiteralPath $cur -Force
            if (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
                throw ("Refusing symlink or NTFS reparse point: " + $cur)
            }
        }
        $parent = [System.IO.Path]::GetDirectoryName($cur)
        if ($parent -eq $cur) {
            break
        }
        $cur = $parent
    }
    return $full
}

function Get-D3D9ProfileLimits {
    param([Parameter(Mandatory = $true)][string]$ProfileName)
    $p = $ProfileName.ToLowerInvariant()
    $table = @{
        'vs_1_1' = @{ max_alu = 128; max_tex = 0; max_total = 128; max_const = 96; max_sampler = 0 }
        'vs_2_0' = @{ max_alu = 256; max_tex = 0; max_total = 256; max_const = 256; max_sampler = 0 }
        'vs_2_a' = @{ max_alu = 256; max_tex = 0; max_total = 256; max_const = 256; max_sampler = 0 }
        'vs_3_0' = @{ max_alu = 512; max_tex = 512; max_total = 512; max_const = 256; max_sampler = 4 }
        'ps_1_1' = @{ max_alu = 8; max_tex = 4; max_total = 12; max_const = 8; max_sampler = 4 }
        'ps_1_4' = @{ max_alu = 16; max_tex = 6; max_total = 22; max_const = 8; max_sampler = 6 }
        'ps_2_0' = @{ max_alu = 64; max_tex = 32; max_total = 96; max_const = 32; max_sampler = 16 }
        'ps_2_a' = @{ max_alu = 512; max_tex = 512; max_total = 512; max_const = 32; max_sampler = 16 }
        'ps_2_b' = @{ max_alu = 512; max_tex = 512; max_total = 512; max_const = 32; max_sampler = 16 }
        'ps_3_0' = @{ max_alu = 512; max_tex = 512; max_total = 512; max_const = 224; max_sampler = 16 }
    }
    if ($table.ContainsKey($p)) {
        return $table[$p]
    }
    return @{ max_alu = 512; max_tex = 512; max_total = 512; max_const = 256; max_sampler = 16 }
}

function Find-WindowsFxcExecutable {
    param([string]$ExplicitPath)
    if ($ExplicitPath -and $ExplicitPath.Trim().Length -gt 0) {
        $checked = Assert-NoReparsePoint -LiteralPath $ExplicitPath
        if (-not [System.IO.File]::Exists($checked)) {
            throw ("Specified fxc.exe does not exist: " + $checked)
        }
        return $checked
    }

    if ([System.Environment]::OSVersion.Platform -ne [System.PlatformID]::Win32NT) {
        return $null
    }

    $candidates = New-Object System.Collections.Generic.List[string]
    $roots = @()
    if ($env:ProgramFiles) {
        $roots += $env:ProgramFiles
    }
    $pf86 = [System.Environment]::GetEnvironmentVariable('ProgramFiles(x86)')
    if ($pf86) {
        $roots += $pf86
    }

    foreach ($baseDir in $roots) {
        $kits10 = Join-Path $baseDir 'Windows Kits\10\bin'
        if ([System.IO.Directory]::Exists($kits10)) {
            $verDirs = @(Get-ChildItem -LiteralPath $kits10 -Directory -ErrorAction SilentlyContinue | Sort-Object Name -Descending)
            foreach ($vd in $verDirs) {
                foreach ($arch in @('x64', 'x86')) {
                    $exe = Join-Path (Join-Path $vd.FullName $arch) 'fxc.exe'
                    if ([System.IO.File]::Exists($exe)) {
                        $candidates.Add($exe)
                    }
                }
            }
            foreach ($arch in @('x64', 'x86')) {
                $directExe = Join-Path (Join-Path $kits10 $arch) 'fxc.exe'
                if ([System.IO.File]::Exists($directExe)) {
                    $candidates.Add($directExe)
                }
            }
        }
        $kits81 = Join-Path $baseDir 'Windows Kits\8.1\bin'
        if ([System.IO.Directory]::Exists($kits81)) {
            foreach ($arch in @('x64', 'x86')) {
                $exe81 = Join-Path (Join-Path $kits81 $arch) 'fxc.exe'
                if ([System.IO.File]::Exists($exe81)) {
                    $candidates.Add($exe81)
                }
            }
        }
    }

    if ($env:DXSDK_DIR) {
        foreach ($arch in @('x64', 'x86')) {
            $dxExe = Join-Path $env:DXSDK_DIR ('Utilities\bin\' + $arch + '\fxc.exe')
            if ([System.IO.File]::Exists($dxExe)) {
                $candidates.Add($dxExe)
            }
        }
    }

    $pathCmd = Get-Command -Name 'fxc.exe' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -ne $pathCmd -and $pathCmd.Source -and [System.IO.File]::Exists($pathCmd.Source)) {
        $candidates.Add($pathCmd.Source)
    }

    foreach ($cand in $candidates) {
        try {
            $safe = Assert-NoReparsePoint -LiteralPath $cand
            if ([System.IO.File]::Exists($safe)) {
                return $safe
            }
        }
        catch {
            continue
        }
    }
    return $null
}

function Remove-HlslComments {
    param([Parameter(Mandatory = $true)][string]$SourceText)
    return [System.Text.RegularExpressions.Regex]::Replace(
        $SourceText,
        '/\*[\s\S]*?\*/|//[^\r\n]*',
        ' '
    )
}

function Get-BalancedBraceBlock {
    param(
        [Parameter(Mandatory = $true)][string]$Text,
        [Parameter(Mandatory = $true)][int]$OpenBraceIndex
    )
    $depth = 0
    $len = $Text.Length
    for ($i = $OpenBraceIndex; $i -lt $len; $i++) {
        $ch = $Text[$i]
        if ($ch -eq '{') {
            $depth++
        }
        elseif ($ch -eq '}') {
            $depth--
            if ($depth -eq 0) {
                return [PSCustomObject]@{
                    Body      = $Text.Substring($OpenBraceIndex + 1, $i - $OpenBraceIndex - 1)
                    NextIndex = $i + 1
                }
            }
        }
    }
    return [PSCustomObject]@{
        Body      = $Text.Substring($OpenBraceIndex + 1)
        NextIndex = $len
    }
}

function Get-FxStaticInspection {
    param(
        [Parameter(Mandatory = $true)][string]$SourceText,
        [Parameter(Mandatory = $true)][string]$DisplayName
    )
    $incMatches = [System.Text.RegularExpressions.Regex]::Matches(
        $SourceText,
        '(?m)^[ \t]*#include[ \t]+[<"]([^>"]+)[>"]'
    )
    $includes = New-Object System.Collections.Generic.List[string]
    foreach ($im in $incMatches) {
        $includes.Add($im.Groups[1].Value)
    }

    $cleaned = Remove-HlslComments -SourceText $SourceText
    $entrypoints = New-Object System.Collections.Generic.List[object]

    $techRegex = New-Object System.Text.RegularExpressions.Regex('\btechnique\s+([A-Za-z_]\w*)\s*\{', [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
    $passRegex = New-Object System.Text.RegularExpressions.Regex('\bpass\s+([A-Za-z_]\w*)?\s*\{', [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
    $compRegex = New-Object System.Text.RegularExpressions.Regex('\b(VertexShader|PixelShader)\s*=\s*compile\s+([vp]s_[0-9]_[0-9a-z]+)\s+([A-Za-z_]\w*)\s*\(', [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)

    $pos = 0
    while ($pos -lt $cleaned.Length) {
        $tm = $techRegex.Match($cleaned, $pos)
        if (-not $tm.Success) {
            break
        }
        $techName = $tm.Groups[1].Value
        $braceAt = $tm.Index + $tm.Length - 1
        $tBlock = Get-BalancedBraceBlock -Text $cleaned -OpenBraceIndex $braceAt
        $pPos = 0
        $pIdx = 0
        while ($pPos -lt $tBlock.Body.Length) {
            $pm = $passRegex.Match($tBlock.Body, $pPos)
            if (-not $pm.Success) {
                break
            }
            $passName = $pm.Groups[1].Value
            if (-not $passName -or $passName.Length -eq 0) {
                $passName = 'Pass_' + $pIdx
            }
            $pBrace = $pm.Index + $pm.Length - 1
            $pBlock = Get-BalancedBraceBlock -Text $tBlock.Body -OpenBraceIndex $pBrace
            $cmList = $compRegex.Matches($pBlock.Body)
            foreach ($cm in $cmList) {
                $entrypoints.Add([PSCustomObject]@{
                    technique = $techName
                    pass      = $passName
                    stage     = $cm.Groups[1].Value
                    profile   = $cm.Groups[2].Value.ToLowerInvariant()
                    entry     = $cm.Groups[3].Value
                })
            }
            $pPos = $pBlock.NextIndex
            $pIdx++
        }
        $pos = $tBlock.NextIndex
    }

    if ($entrypoints.Count -eq 0) {
        $fallbackMatches = $compRegex.Matches($cleaned)
        foreach ($fm in $fallbackMatches) {
            $entrypoints.Add([PSCustomObject]@{
                technique = '(top-level)'
                pass      = 'Pass_0'
                stage     = $fm.Groups[1].Value
                profile   = $fm.Groups[2].Value.ToLowerInvariant()
                entry     = $fm.Groups[3].Value
            })
        }
    }

    $powCount = ([System.Text.RegularExpressions.Regex]::Matches($cleaned, '\bpow\s*\(')).Count
    $tex2dCount = ([System.Text.RegularExpressions.Regex]::Matches($cleaned, '\btex2D(?:lod|proj|bias|grad)?\s*\(')).Count

    $constRegs = New-Object System.Collections.Generic.List[object]
    $cMatches = [System.Text.RegularExpressions.Regex]::Matches(
        $cleaned,
        '\b([A-Za-z_]\w*)\s+([A-Za-z_]\w*)(?:\s*\[\s*(\d+)\s*\])?\s*:\s*register\s*\(\s*(?:(vs|ps)\s*,\s*)?c(\d+)\s*\)',
        [System.Text.RegularExpressions.RegexOptions]::IgnoreCase
    )
    foreach ($m in $cMatches) {
        $dom = 'shared'
        if ($m.Groups[4].Success -and $m.Groups[4].Value.Length -gt 0) {
            $dom = $m.Groups[4].Value.ToLowerInvariant()
        }
        $constRegs.Add([PSCustomObject]@{
            type     = $m.Groups[1].Value
            name     = $m.Groups[2].Value
            domain   = $dom
            register = ('c' + $m.Groups[5].Value)
        })
    }

    $samplerRegs = New-Object System.Collections.Generic.List[object]
    $sMatches = [System.Text.RegularExpressions.Regex]::Matches(
        $cleaned,
        '\b(sampler[A-Za-z0-9_]*)\s+([A-Za-z_]\w*)\s*:\s*register\s*\(\s*(?:(vs|ps)\s*,\s*)?s(?:\[\s*(\d+)\s*\]|(\d+))\s*\)',
        [System.Text.RegularExpressions.RegexOptions]::IgnoreCase
    )
    foreach ($sm in $sMatches) {
        $sDom = 'ps'
        if ($sm.Groups[3].Success -and $sm.Groups[3].Value.Length -gt 0) {
            $sDom = $sm.Groups[3].Value.ToLowerInvariant()
        }
        $sIdx = $sm.Groups[5].Value
        if ($sm.Groups[4].Success -and $sm.Groups[4].Value.Length -gt 0) {
            $sIdx = $sm.Groups[4].Value
        }
        $samplerRegs.Add([PSCustomObject]@{
            type    = $sm.Groups[1].Value
            name    = $sm.Groups[2].Value
            domain  = $sDom
            sampler = ('s' + $sIdx)
        })
    }

    return [PSCustomObject]@{
        file               = $DisplayName
        includes           = $includes.ToArray()
        entrypoints        = $entrypoints.ToArray()
        static_pow_sites   = $powCount
        static_tex2d_sites = $tex2dCount
        constant_registers = $constRegs.ToArray()
        sampler_registers  = $samplerRegs.ToArray()
    }
}

function Parse-FxcDisassemblyListing {
    param(
        [Parameter(Mandatory = $true)][string]$ListingText,
        [Parameter(Mandatory = $true)][string]$ProfileName
    )
    $totalSlots = $null
    $texSlots = $null
    $aluSlots = $null

    $mSplit = [System.Text.RegularExpressions.Regex]::Match(
        $ListingText,
        'approximately\s+(\d+)\s+instruction\s+slots?\s+used\s*\(\s*(\d+)\s+texture\s*,\s*(\d+)\s+arithmetic\s*\)',
        [System.Text.RegularExpressions.RegexOptions]::IgnoreCase
    )
    if ($mSplit.Success) {
        $totalSlots = [int]$mSplit.Groups[1].Value
        $texSlots = [int]$mSplit.Groups[2].Value
        $aluSlots = [int]$mSplit.Groups[3].Value
    }
    else {
        $mSingle = [System.Text.RegularExpressions.Regex]::Match(
            $ListingText,
            'approximately\s+(\d+)\s+instruction\s+slots?\s+used',
            [System.Text.RegularExpressions.RegexOptions]::IgnoreCase
        )
        if ($mSingle.Success) {
            $totalSlots = [int]$mSingle.Groups[1].Value
            $texOps = ([System.Text.RegularExpressions.Regex]::Matches($ListingText, '(?m)^\s*tex[a-z0-9_]*\b')).Count
            $texSlots = $texOps
            $aluSlots = [Math]::Max(0, $totalSlots - $texOps)
        }
    }

    $boundRegs = New-Object System.Collections.Generic.List[object]
    $regLines = [System.Text.RegularExpressions.Regex]::Matches(
        $ListingText,
        '(?m)^//\s+([A-Za-z_][A-Za-z0-9_$]*)\s+([csib]\d+)\s+(\d+)\s*$'
    )
    foreach ($rl in $regLines) {
        $boundRegs.Add([PSCustomObject]@{
            name     = $rl.Groups[1].Value
            register = $rl.Groups[2].Value
            size     = [int]$rl.Groups[3].Value
        })
    }

    $limits = Get-D3D9ProfileLimits -ProfileName $ProfileName
    $aluPct = $null
    $texPct = $null
    $nearCap = $false
    if ($null -ne $aluSlots -and $limits.max_alu -gt 0) {
        $aluPct = [Math]::Round((100.0 * $aluSlots) / $limits.max_alu, 1)
        if ($aluPct -ge 85.0) {
            $nearCap = $true
        }
    }
    if ($null -ne $texSlots -and $limits.max_tex -gt 0) {
        $texPct = [Math]::Round((100.0 * $texSlots) / $limits.max_tex, 1)
        if ($texPct -ge 85.0) {
            $nearCap = $true
        }
    }

    return [PSCustomObject]@{
        total_instruction_slots = $totalSlots
        tex_instruction_slots   = $texSlots
        alu_instruction_slots   = $aluSlots
        alu_budget_pct          = $aluPct
        tex_budget_pct          = $texPct
        near_hardware_limit     = $nearCap
        fxc_bound_registers     = $boundRegs.ToArray()
    }
}

function Invoke-FxcEntrypointCompile {
    param(
        [Parameter(Mandatory = $true)][string]$FxcExe,
        [Parameter(Mandatory = $true)][string]$FxFullPath,
        [Parameter(Mandatory = $true)][string]$ProfileName,
        [Parameter(Mandatory = $true)][string]$EntryName,
        [Parameter(Mandatory = $true)][string]$OptLevel,
        [AllowEmptyCollection()][string[]]$ExtraIncludes = @()
    )
    $workDir = Join-Path ([System.IO.Path]::GetTempPath()) ('kritika-p5-fxc-' + [System.Guid]::NewGuid().ToString('N'))
    $null = [System.IO.Directory]::CreateDirectory($workDir)
    $asmPath = Join-Path $workDir 'out.asm'
    $binPath = Join-Path $workDir 'out.fxo'

    try {
        $argList = New-Object System.Collections.Generic.List[string]
        $argList.Add('/nologo')
        $argList.Add('/' + $OptLevel)
        $argList.Add('/T')
        $argList.Add($ProfileName)
        $argList.Add('/E')
        $argList.Add($EntryName)
        foreach ($inc in $ExtraIncludes) {
            if ($inc -and $inc.Trim().Length -gt 0) {
                $argList.Add('/I')
                $argList.Add($inc)
            }
        }
        $argList.Add('/Fc')
        $argList.Add($asmPath)
        $argList.Add('/Fo')
        $argList.Add($binPath)
        $argList.Add($FxFullPath)

        $quotedArgs = New-Object System.Collections.Generic.List[string]
        foreach ($a in $argList) {
            if ($a -match '[\s"]') {
                $quotedArgs.Add('"' + $a.Replace('"', '\"') + '"')
            }
            else {
                $quotedArgs.Add($a)
            }
        }

        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = $FxcExe
        $psi.Arguments = ($quotedArgs.ToArray() -join ' ')
        $psi.WorkingDirectory = [System.IO.Path]::GetDirectoryName($FxFullPath)
        $psi.UseShellExecute = $false
        $psi.CreateNoWindow = $true
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true

        $proc = [System.Diagnostics.Process]::Start($psi)
        $stdoutText = $proc.StandardOutput.ReadToEnd()
        $stderrText = $proc.StandardError.ReadToEnd()
        $exited = $proc.WaitForExit(45000)
        if (-not $exited) {
            try { $proc.Kill() } catch {}
            throw ("fxc.exe timed out after 45s on " + $FxFullPath + " :: " + $EntryName)
        }
        $code = $proc.ExitCode
        $proc.Dispose()

        if ($code -ne 0 -or -not [System.IO.File]::Exists($asmPath) -or -not [System.IO.File]::Exists($binPath)) {
            return [PSCustomObject]@{
                compiled        = $false
                exit_code       = $code
                stderr          = $stderrText.Trim()
                stdout          = $stdoutText.Trim()
                slots           = $null
                bytecode_bytes  = $null
                bytecode_sha256 = $null
                assembly_sha256 = $null
            }
        }

        $listing = [System.IO.File]::ReadAllText($asmPath, [System.Text.Encoding]::UTF8)
        $parsedSlots = Parse-FxcDisassemblyListing -ListingText $listing -ProfileName $ProfileName
        $binLen = (Get-Item -LiteralPath $binPath).Length
        $binHash = Get-FileSha256Hex -LiteralPath $binPath
        $asmHash = Get-FileSha256Hex -LiteralPath $asmPath

        return [PSCustomObject]@{
            compiled        = $true
            exit_code       = 0
            stderr          = $stderrText.Trim()
            stdout          = $stdoutText.Trim()
            slots           = $parsedSlots
            bytecode_bytes  = $binLen
            bytecode_sha256 = $binHash
            assembly_sha256 = $asmHash
        }
    }
    finally {
        if ([System.IO.Directory]::Exists($workDir)) {
            [System.IO.Directory]::Delete($workDir, $true)
        }
    }
}

function Invoke-SelfTestSuite {
    $sampleFx = @"
#include "../Shaders/include/common.fx"
float4x4 g_WVP : register(vs, c0);
float4 g_Tint  : register(ps, c0);
sampler2D s_Diffuse : register(s0);
sampler   s_Bracket : register( s[1] );

float4 Normal_PS20(float2 uv : TEXCOORD0) : COLOR0 {
    float4 c = tex2D(s_Diffuse, uv);
    return float4(pow(max(c.rgb, 0.0001), 2.2), c.a) * g_Tint;
}

technique Normal {
    pass P0 {
        PixelShader = compile ps_2_0 Normal_PS20();
    }
}
"@
    $insp = Get-FxStaticInspection -SourceText $sampleFx -DisplayName 'Silhouette_Fixture.fx'
    if ($insp.entrypoints.Count -ne 1 -or $insp.entrypoints[0].profile -ne 'ps_2_0' -or $insp.entrypoints[0].entry -ne 'Normal_PS20') {
        throw 'SelfTest failed: technique/pass/entrypoint parser mismatch.'
    }
    if ($insp.static_pow_sites -ne 1 -or $insp.static_tex2d_sites -ne 1) {
        throw 'SelfTest failed: pow/tex2D counter mismatch.'
    }
    if ($insp.constant_registers.Count -ne 2 -or $insp.sampler_registers.Count -ne 2) {
        throw 'SelfTest failed: register/sampler binding count mismatch.'
    }
    if ($insp.sampler_registers[0].sampler -ne 's0' -or $insp.sampler_registers[1].sampler -ne 's1') {
        throw 'SelfTest failed: sampler register bracket syntax s[1] parser mismatch.'
    }

    $sampleAsm = @"
//
// Generated by Microsoft (R) HLSL Shader Compiler 10.1
//
// Parameters:
//   float4 g_Tint;
//   sampler2D s_Diffuse;
//
// Registers:
//
//   Name         Reg   Size
//   ------------ ----- ----
//   g_Tint       c0       1
//   s_Diffuse    s0       1
//
    ps_2_0
    def c1, 0.0001, 2.20000005, 0, 0
    dcl t0.xy
    dcl_2d s0
    texld r0, t0, s0
    max r1.xyz, r0, c1.x
    log r1.x, r1.x
    log r1.y, r1.y
    log r1.z, r1.z
    mul r1.xyz, r1, c1.y
    exp r2.x, r1.x
    exp r2.y, r1.y
    exp r2.z, r1.z
    mov r2.w, r0.w
    mul r0, r2, c0
    mov oC0, r0

// approximately 13 instruction slots used (1 texture, 12 arithmetic)
"@
    $parsed = Parse-FxcDisassemblyListing -ListingText $sampleAsm -ProfileName 'ps_2_0'
    if ($parsed.total_instruction_slots -ne 13 -or $parsed.tex_instruction_slots -ne 1 -or $parsed.alu_instruction_slots -ne 12) {
        throw 'SelfTest failed: FXC instruction slot parser mismatch.'
    }
    if ($parsed.fxc_bound_registers.Count -ne 2) {
        throw 'SelfTest failed: FXC register table parser mismatch.'
    }

    return [PSCustomObject]@{
        self_test       = $true
        ok              = $true
        ps_version      = $PSVersionTable.PSVersion.ToString()
        parsed_slots    = $parsed
        static_fixture  = $insp
        note            = 'Synthetic parser self-test only; real game shader slot counts require Windows fxc.exe on -ShaderRoot.'
    }
}

if ($SelfTest) {
    $stOut = Invoke-SelfTestSuite
    $jsonOut = $stOut | ConvertTo-Json -Depth 8
    if ($OutputJson -and $OutputJson.Trim().Length -gt 0) {
        $destFull = [System.IO.Path]::GetFullPath($OutputJson)
        $destDir = [System.IO.Path]::GetDirectoryName($destFull)
        if ($destDir -and -not [System.IO.Directory]::Exists($destDir)) {
            $null = [System.IO.Directory]::CreateDirectory($destDir)
        }
        [System.IO.File]::WriteAllText($destFull, ($jsonOut + "`r`n"), (New-Object System.Text.UTF8Encoding($false)))
    }
    else {
        Write-Output $jsonOut
    }
    exit 0
}

if (-not $ShaderRoot -or $ShaderRoot.Trim().Length -eq 0) {
    throw 'Supply -ShaderRoot <path-to-fx-directory> or run -SelfTest.'
}

$safeRoot = Assert-NoReparsePoint -LiteralPath $ShaderRoot
if (-not [System.IO.Directory]::Exists($safeRoot)) {
    throw ("ShaderRoot directory not found: " + $safeRoot)
}

$resolvedFxc = $null
if (-not $AllowStaticOnly -or ($FxcPath -and $FxcPath.Trim().Length -gt 0)) {
    $resolvedFxc = Find-WindowsFxcExecutable -ExplicitPath $FxcPath
}
if ($null -eq $resolvedFxc -and -not $AllowStaticOnly) {
    throw 'Official Windows fxc.exe was not found in Windows Kits 10/8.1, DXSDK_DIR, or PATH. Install Windows 10/11 SDK, pass -FxcPath, or use -AllowStaticOnly for offline static AST discovery.'
}

$fxcMeta = $null
if ($null -ne $resolvedFxc) {
    $verInfo = [System.Diagnostics.FileVersionInfo]::GetVersionInfo($resolvedFxc)
    $fxcMeta = [PSCustomObject]@{
        path         = $resolvedFxc
        file_version = $verInfo.FileVersion
        sha256       = (Get-FileSha256Hex -LiteralPath $resolvedFxc)
    }
}

$fxFiles = @(Get-ChildItem -LiteralPath $safeRoot -Recurse -File -Filter '*.fx' | Sort-Object FullName)
$fileReports = New-Object System.Collections.Generic.List[object]
$totalEntrypoints = 0
$compiledOk = 0
$compiledFailed = 0
$maxAluObserved = 0
$maxTexObserved = 0

foreach ($fx in $fxFiles) {
    $fxFull = Assert-NoReparsePoint -LiteralPath $fx.FullName
    $relName = $fxFull.Substring($safeRoot.Length).TrimStart('\', '/').Replace('\', '/')
    $rawBytes = [System.IO.File]::ReadAllBytes($fxFull)
    $latin1 = [System.Text.Encoding]::GetEncoding('ISO-8859-1').GetString($rawBytes)
    $fxHash = Get-FileSha256Hex -LiteralPath $fxFull

    $staticInfo = Get-FxStaticInspection -SourceText $latin1 -DisplayName $relName
    $entryResults = New-Object System.Collections.Generic.List[object]

    foreach ($ep in $staticInfo.entrypoints) {
        $totalEntrypoints++
        if ($null -ne $resolvedFxc) {
            $comp = Invoke-FxcEntrypointCompile `
                -FxcExe $resolvedFxc `
                -FxFullPath $fxFull `
                -ProfileName $ep.profile `
                -EntryName $ep.entry `
                -OptLevel $OptimizationLevel `
                -ExtraIncludes $IncludeDirs

            if ($comp.compiled) {
                $compiledOk++
                if ($null -ne $comp.slots.alu_instruction_slots -and $comp.slots.alu_instruction_slots -gt $maxAluObserved) {
                    $maxAluObserved = $comp.slots.alu_instruction_slots
                }
                if ($null -ne $comp.slots.tex_instruction_slots -and $comp.slots.tex_instruction_slots -gt $maxTexObserved) {
                    $maxTexObserved = $comp.slots.tex_instruction_slots
                }
            }
            else {
                $compiledFailed++
            }

            $entryResults.Add([PSCustomObject]@{
                technique       = $ep.technique
                pass            = $ep.pass
                stage           = $ep.stage
                profile         = $ep.profile
                entry           = $ep.entry
                fxc_compiled    = $comp.compiled
                exit_code       = $comp.exit_code
                slots           = $comp.slots
                bytecode_bytes  = $comp.bytecode_bytes
                bytecode_sha256 = $comp.bytecode_sha256
                assembly_sha256 = $comp.assembly_sha256
                diagnostics     = $comp.stderr
            })
        }
        else {
            $entryResults.Add([PSCustomObject]@{
                technique       = $ep.technique
                pass            = $ep.pass
                stage           = $ep.stage
                profile         = $ep.profile
                entry           = $ep.entry
                fxc_compiled    = $null
                exit_code       = $null
                slots           = $null
                bytecode_bytes  = $null
                bytecode_sha256 = $null
                assembly_sha256 = $null
                diagnostics     = 'fxc.exe not executed (-AllowStaticOnly)'
            })
        }
    }

    $fileReports.Add([PSCustomObject]@{
        file               = $relName
        bytes              = $rawBytes.Length
        sha256             = $fxHash
        includes           = $staticInfo.includes
        static_pow_sites   = $staticInfo.static_pow_sites
        static_tex2d_sites = $staticInfo.static_tex2d_sites
        constant_registers = $staticInfo.constant_registers
        sampler_registers  = $staticInfo.sampler_registers
        entrypoints        = $entryResults.ToArray()
    })
}

$reportDoc = [PSCustomObject]@{
    schema              = 1
    phase               = 'P5-S06-VFX-Shader-Lab'
    fxc_executed        = ($null -ne $resolvedFxc)
    fxc_compiler        = $fxcMeta
    optimization_level  = $OptimizationLevel
    shader_files_total  = $fxFiles.Count
    entrypoints_total   = $totalEntrypoints
    entrypoints_passed  = $compiledOk
    entrypoints_failed  = $compiledFailed
    peak_alu_slots_used = $(if ($null -ne $resolvedFxc) { $maxAluObserved } else { $null })
    peak_tex_slots_used = $(if ($null -ne $resolvedFxc) { $maxTexObserved } else { $null })
    shaders             = $fileReports.ToArray()
}

$finalJson = $reportDoc | ConvertTo-Json -Depth 10
if ($OutputJson -and $OutputJson.Trim().Length -gt 0) {
    $outFull = [System.IO.Path]::GetFullPath($OutputJson)
    $outDir = [System.IO.Path]::GetDirectoryName($outFull)
    if ($outDir -and -not [System.IO.Directory]::Exists($outDir)) {
        $null = [System.IO.Directory]::CreateDirectory($outDir)
    }
    [System.IO.File]::WriteAllText($outFull, ($finalJson + "`r`n"), (New-Object System.Text.UTF8Encoding($false)))
}
else {
    Write-Output $finalJson
}

if ($null -ne $resolvedFxc -and $compiledFailed -gt 0) {
    exit 1
}
exit 0
