# 【模块职责】在 Windows 构建原生启动器，并按显式选择建立快捷方式。
# 【上游入口与下游输出】从本仓启动目录读取 KritikaLauncher.cs 等配置并输出本机 WinExe。
# 【线程模型与不变量】脚本设严格模式；非 Windows 主动拒绝，不能把解析成功当编译。
# 【安全修改指南（供人类与轻量 AI 阅读）】确认 PowerShell Parser 无误；实际编译与快捷方式只能在 Windows私有目录试。
[CmdletBinding()]
param([switch]$CreateShortcut, [string]$OutputDirectory)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    throw 'Windows is required for the native WinExe build.'
}
$bin = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$csc = Join-Path $env:SystemRoot 'Microsoft.NET/Framework/v4.0.30319/csc.exe'
if (![IO.File]::Exists($csc)) {
    throw 'The Windows .NET Framework csc.exe is unavailable.'
}
$sourceList = Join-Path $PSScriptRoot 'KritikaLauncher.sources'
$sources = @(Get-Content -LiteralPath $sourceList | ForEach-Object { Join-Path $PSScriptRoot $_ })
$manifest = Join-Path $PSScriptRoot 'KritikaLauncher.manifest'
$destination = $bin
if (-not [string]::IsNullOrWhiteSpace($OutputDirectory)) {
    if ($CreateShortcut) {
        throw 'A validation output directory cannot install a player shortcut.'
    }
    $destination = [IO.Path]::GetFullPath($OutputDirectory)
    if (-not [IO.Directory]::Exists($destination)) {
        throw 'The selected launcher output directory does not exist.'
    }
}
$exe = Join-Path $destination 'KritikaLauncher.exe'
$tmp = Join-Path $destination ('KritikaLauncher.' + [Guid]::NewGuid().ToString('N') + '.exe')
$backup = $tmp + '.previous'
try {
    $flags = @('/nologo', '/langversion:5', '/platform:x86', '/target:winexe', '/optimize+', '/codepage:65001',
    '/r:System.Windows.Forms.dll', '/r:System.Drawing.dll', '/r:System.Management.dll', '/r:System.Xml.dll')
    if ([IO.File]::Exists($manifest)) {
        $flags += ('/win32manifest:' + $manifest)
    }
    # Embed the same shipping XML; the portable settings entry may have no profiles directory.
    $pictureNames = @('potato-512mb-720p-30fps', 'desktop-mid-120fps', 'desktop-high-144hz', 'desktop-ultra-240hz')
    foreach ($name in $pictureNames) {
        $profile = Join-Path $bin ('profiles/p9/' + $name + '.xml')
        $flags += ('/resource:' + $profile + ',Kritika.Picture.' + $name)
    }
    $flags += @('/out:' + $tmp) + $sources
    & $csc @flags
    if ($LASTEXITCODE -ne 0 -or ![IO.File]::Exists($tmp)) {
        throw 'Native launcher compilation failed.'
    }
    if ([IO.File]::Exists($exe)) {
        [IO.File]::Replace($tmp, $exe, $backup)
        [IO.File]::Delete($backup)
    } else {
        [IO.File]::Move($tmp, $exe)
    }
} finally {
    if ([IO.File]::Exists($tmp)) {
        [IO.File]::Delete($tmp)
    }
}
if ($CreateShortcut) {
    $shell = New-Object -ComObject WScript.Shell
    $link = $shell.CreateShortcut((Join-Path $bin 'KritikaStart.lnk'))
    $link.TargetPath = $exe
    $link.WorkingDirectory = $bin
    $link.Description = 'Kritika offline native launcher'
    $link.Save()
}
Write-Output 'Native launcher built. Open KritikaLauncher.exe directly for a windowless launch.'
