# 【模块职责】提供本机 DXVK 状态、显式安装与回滚命令。
# 【上游入口与下游输出】接收选定 DLL 与游戏目录，校验 PE32/x86 并记录实际文件散列及恢复元数据。
# 【线程模型与不变量】顺序执行；回滚前检查摘要，不能覆盖用户另行改动的文件。
# 【安全修改指南（供人类与轻量 AI 阅读）】改安全守卫先测 PowerShell Parser；不得在实际游戏目录运行安装或回滚测试。
[CmdletBinding()]
param(
[ValidateSet('Status', 'Install', 'Rollback')][string]$Action = 'Status',
[string]$DllPath = '',
[string]$GameDir = ''
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ([string]::IsNullOrWhiteSpace($GameDir)) {
    $GameDir = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
} else {
    $GameDir = [IO.Path]::GetFullPath($GameDir)
}
$targetDll = Join-Path $GameDir 'd3d9.dll'
$targetConf = Join-Path $GameDir 'dxvk.conf'
$stateFile = Join-Path $GameDir 'dxvk.managed.json'

function Test-Pe32X86([string]$Path) {
    $fs = [IO.File]::OpenRead($Path)
    try {
        $br = New-Object IO.BinaryReader($fs)
        if ($fs.Length -lt 64 -or $br.ReadUInt16() -ne 0x5A4D) {
            return $false
        }
        $fs.Position = 60
        $off = $br.ReadUInt32()
        if ($off -lt 64 -or $off -gt ($fs.Length - 26)) {
            return $false
        }
        $fs.Position = $off
        if ($br.ReadUInt32() -ne 0x00004550) {
            return $false
        }
        $machine = $br.ReadUInt16()
        return ($machine -eq 0x014C)
    } finally {
        $fs.Dispose()
    }
}

if ($Action -eq 'Status') {
    $installed = [IO.File]::Exists($targetDll)
    $managed = [IO.File]::Exists($stateFile)
    $isX86 = $false
    if ($installed) {
        $isX86 = Test-Pe32X86 $targetDll
    }
    $info = [ordered]@{
        game_dir = $GameDir
        d3d9_dll_present = $installed
        d3d9_dll_is_x86 = $isX86
        dxvk_conf_present = [IO.File]::Exists($targetConf)
        managed_by_script = $managed
    }
    Write-Output ($info | ConvertTo-Json)
    exit 0
}

if ($Action -eq 'Rollback') {
    if (![IO.File]::Exists($stateFile)) {
        Write-Output 'DXVK is not installed by manage-dxvk.ps1; nothing removed.'
        exit 0
    }
    $meta = Get-Content -LiteralPath $stateFile -Raw | ConvertFrom-Json
    if ([IO.File]::Exists($targetDll)) {
        $sha = (Get-FileHash -Algorithm SHA256 -LiteralPath $targetDll).Hash.ToLowerInvariant()
        if ($sha -cne $meta.dll_sha256) {
            throw 'Refusing rollback: d3d9.dll was modified outside manage-dxvk.ps1.'
        }
        [IO.File]::Delete($targetDll)
    }
    if ([IO.File]::Exists($targetConf)) {
        $sha = (Get-FileHash -Algorithm SHA256 -LiteralPath $targetConf).Hash.ToLowerInvariant()
        if ($sha -cne $meta.conf_sha256) {
            throw 'Refusing rollback: dxvk.conf was modified outside manage-dxvk.ps1.'
        }
        [IO.File]::Delete($targetConf)
    }
    [IO.File]::Delete($stateFile)
    Write-Output 'DXVK rolled back cleanly. Native Direct3D 9 path restored.'
    exit 0
}

if ([string]::IsNullOrWhiteSpace($DllPath) -or ![IO.File]::Exists($DllPath)) {
    throw 'Pass -DllPath pointing to an official 32-bit DXVK x32\d3d9.dll.'
}
if ([IO.File]::Exists($targetDll) -and ![IO.File]::Exists($stateFile)) {
    throw 'An unmanaged d3d9.dll already exists in GameDir; refusing to overwrite.'
}
if (!(Test-Pe32X86 $DllPath)) {
    throw 'Provided d3d9.dll is not a 32-bit x86 PE32 binary (JFZR.exe requires x32\d3d9.dll).'
}
$running = @(Get-Process -Name 'JFZR' -ErrorAction SilentlyContinue)
if ($running.Count -gt 0) {
    throw 'Close JFZR.exe before installing DXVK.'
}

$confText = @(
'# Kritika (JFZR.exe 32-bit DX9) tuned DXVK config',
'# Frame rate cap & exact monitor-Hz lock are controlled by KritikaLauncher',
'd3d9.maxFrameRate = 0',
'd3d9.presentInterval = 0',
'd3d9.deferSurfaceCreation = True',
'd3d9.lenientClear = True',
'dxvk.enableGraphicsPipelineLibrary = Auto',
'dxvk.hud = 0'
) -join "`r`n"
[IO.File]::Copy($DllPath, $targetDll, $true)
[IO.File]::WriteAllText($targetConf, ($confText + "`r`n"), (New-Object Text.UTF8Encoding($false)))
$meta = [ordered]@{
    installed_utc = [DateTime]::UtcNow.ToString('o')
    dll_sha256 = (Get-FileHash -Algorithm SHA256 -LiteralPath $targetDll).Hash.ToLowerInvariant()
    conf_sha256 = (Get-FileHash -Algorithm SHA256 -LiteralPath $targetConf).Hash.ToLowerInvariant()
}
[IO.File]::WriteAllText($stateFile, (($meta | ConvertTo-Json) + "`r`n"), (New-Object Text.UTF8Encoding($false)))
Write-Output 'DXVK 32-bit installed with Kritika dxvk.conf. Run -Action Rollback anytime to revert.'
