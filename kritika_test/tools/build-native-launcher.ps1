[CmdletBinding()]
param([switch]$CreateShortcut)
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
$src = Join-Path $PSScriptRoot 'KritikaLauncher.cs'
$manifest = Join-Path $PSScriptRoot 'KritikaLauncher.manifest'
$exe = Join-Path $bin 'KritikaLauncher.exe'
$tmp = Join-Path $bin ('KritikaLauncher.' + [Guid]::NewGuid().ToString('N') + '.exe')
$backup = $tmp + '.previous'
try {
    $flags = @('/nologo', '/langversion:5', '/platform:x86', '/target:winexe', '/optimize+', '/codepage:65001',
    '/r:System.Windows.Forms.dll', '/r:System.Drawing.dll', '/r:System.Management.dll', '/r:System.Xml.dll')
    if ([IO.File]::Exists($manifest)) {
        $flags += ('/win32manifest:' + $manifest)
    }
    $flags += @(('/out:' + $tmp), $src)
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
