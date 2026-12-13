[CmdletBinding()]param([string]$Output = (Join-Path $PSScriptRoot 'KritikaGM.exe'))
$ErrorActionPreference = 'Stop'
$fx = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319'
$compiler = Join-Path $fx 'csc.exe'
if (!(Test-Path $compiler)) {
    throw 'Enable Microsoft .NET Framework 4.x first.'
}
Add-Type -AssemblyName System.Drawing
Add-Type -TypeDefinition `
    'public static class IconCleanup {
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    public static extern bool DestroyIcon(System.IntPtr hIcon);
}'
$ico = Join-Path ([IO.Path]::GetTempPath()) ([Guid]::NewGuid().ToString('N') + '.ico')
$img = New-Object Drawing.Bitmap 64, 64
$g = [Drawing.Graphics]::FromImage($img)
$font = New-Object Drawing.Font 'Segoe UI', 34, ([Drawing.FontStyle]::Bold)
$brush = New-Object Drawing.SolidBrush ([Drawing.Color]::FromArgb(172, 246, 165))
try {
    $g.Clear([Drawing.Color]::FromArgb(16, 21, 24))
    $g.DrawString('K', $font, $brush, 8, 1)
    $h = $img.GetHicon()
    try {
        $f = [IO.File]::Create($ico)
        try {
            [Drawing.Icon]::FromHandle($h).Save($f)
        } finally {
            $f.Close()
        }
    } finally {
        [void][IconCleanup]::DestroyIcon($h)
    }
    $refs = @('/r:System.dll', '/r:System.Drawing.dll', '/r:System.Windows.Forms.dll', `
        '/r:System.Web.Extensions.dll')
    & $compiler /nologo /codepage:65001 /target:winexe /platform:x86 /warnaserror /optimize+ "/out:$Output" `
        "/win32icon:$ico" "/win32manifest:$PSScriptRoot\KritikaGM.manifest" @refs "$PSScriptRoot\KritikaGM.cs"
    if ($LASTEXITCODE) {
        throw 'KritikaGM build failed'
    }
} finally {
    $font.Dispose()
    $brush.Dispose()
    $g.Dispose()
    $img.Dispose()
    if (Test-Path $ico) {
        Remove-Item -LiteralPath $ico
    }
}
