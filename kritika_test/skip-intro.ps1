param([int]$First = 80, [int]$Second = 140, [string]$Key = "ESC")
# The startup intro movie never finishes (bink decode/present stalls) and
# leaves a black window. Nudging ESC advances it to channel/character select.
Add-Type @"
using System;
using System.Runtime.InteropServices;

public class SkipKey {
    [DllImport("user32.dll")]
    public static extern bool SetForegroundWindow(IntPtr h);

    [DllImport("user32.dll")]
    public static extern void keybd_event(byte b, byte s, uint f, UIntPtr e);
}
"@
$vk = if ($Key -eq "ENTER") {
    0x0D
} else {
    0x1B
}
function Ping-Key {
    $p = Get-Process JFZR -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $p) {
        return
    }
    [SkipKey]::keybd_event(0x12, 0, 0, [UIntPtr]::Zero)
    [SkipKey]::keybd_event(0x12, 0, 2, [UIntPtr]::Zero)
    [SkipKey]::SetForegroundWindow($p.MainWindowHandle) | Out-Null
    Start-Sleep -Milliseconds 300
    [SkipKey]::keybd_event([byte]$vk, 0, 0, [UIntPtr]::Zero)
    Start-Sleep -Milliseconds 120
    [SkipKey]::keybd_event([byte]$vk, 0, 2, [UIntPtr]::Zero)
    Write-Output ("KEY_SENT " + $Key)
}
Start-Sleep -Seconds $First
Ping-Key
Start-Sleep -Seconds ($Second - $First)
Ping-Key