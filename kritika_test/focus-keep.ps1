param([int]$Seconds = 180)
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class FgKeep {
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern void keybd_event(byte bVk, byte bScan, uint dwFlags, UIntPtr dwExtraInfo);
}
"@
$p = $null
for ($w = 0; $w -lt 180; $w++) {
    $p = Get-Process JFZR -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($p -and $p.MainWindowHandle -ne [IntPtr]::Zero) {
        break
    }
    Start-Sleep -Milliseconds 500
}
if (-not $p) {
    Write-Output "NO_PROCESS"
    exit 1
}
$h = $p.MainWindowHandle
$end = (Get-Date).AddSeconds($Seconds)
$n = 0
$ok = 0
while ((Get-Date) -lt $end) {
    $cur = Get-Process JFZR -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $cur) {
        Write-Output "GAME_EXITED"
        break
    }
    $h = $cur.MainWindowHandle
    if ($h -ne [IntPtr]::Zero) {
        if ([FgKeep]::GetForegroundWindow() -ne $h) {
            [FgKeep]::keybd_event(0x12, 0, 0, [UIntPtr]::Zero)
            [FgKeep]::keybd_event(0x12, 0, 2, [UIntPtr]::Zero)
            [FgKeep]::SetForegroundWindow($h) | Out-Null
            $n++
        }
        if ([FgKeep]::GetForegroundWindow() -eq $h) {
            $ok++
        }
    }
    Start-Sleep -Milliseconds 400
}
Write-Output ("KEEPER_DONE reassert=" + $n + " okSamples=" + $ok)