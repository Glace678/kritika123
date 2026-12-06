param([string]$Option = "")
# 1) Match option.xml resolution to the current desktop mode (mismatch =>
#    fully black D3D9 window). 2) Force windowed mode so the frame can be
#    captured/composited (fullscreen-exclusive breaks CopyFromScreen).
Add-Type -AssemblyName System.Windows.Forms
if ($Option -eq "") { $Option = Join-Path $PSScriptRoot "option.xml" }
if (-not (Test-Path -LiteralPath $Option)) { Write-Output "NO_OPTION"; exit 1 }
$b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
$w = $b.Width; $h = $b.Height
$t = [System.IO.File]::ReadAllText($Option, [System.Text.Encoding]::Unicode)
$new = [regex]::Replace($t, '<Resolution type="int2" value="\([^)]*\)" />', "<Resolution type=`"int2`" value=`"($w, $h )`" />")
$new = [regex]::Replace($new, '<ScreenMode type="uint32" value="\d+" />', '<ScreenMode type="uint32" value="0" />')
if ($new -ne $t) {
  [System.IO.File]::WriteAllText($Option, $new, [System.Text.Encoding]::Unicode)
  Write-Output "OPTION_SET ${w}x${h} windowed"
} else {
  Write-Output "OPTION_OK ${w}x${h}"
}