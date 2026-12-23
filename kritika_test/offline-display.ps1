# Read-only native display enumeration and windowed/fullscreen settings; no process is launched.
$native = @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

public static class KritikaOfflineDisplay {
    [StructLayout(LayoutKind.Sequential)]
    struct Mode {
        public uint width, height, refresh, format;
    }

    [DllImport("d3d9.dll")]
    static extern IntPtr Direct3DCreate9(uint sdk);

    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    delegate int GetDisplay(IntPtr self, uint adapter, out Mode mode);

    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    delegate uint Count(IntPtr self, uint adapter, uint format);

    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    delegate int GetMode(IntPtr self, uint a, uint fmt, uint idx, out Mode m);

    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    delegate uint Release(IntPtr self);

    static Delegate At(IntPtr p, int i, Type t) {
        return Marshal.GetDelegateForFunctionPointer(
            Marshal.ReadIntPtr(Marshal.ReadIntPtr(p), i * IntPtr.Size), t);
    }

    public static string[] Modes() {
        IntPtr p = Direct3DCreate9(32);
        if (p == IntPtr.Zero) {
            throw new InvalidOperationException("D3D9 unavailable");
        }
        try {
            Mode desktop;
            if (((GetDisplay)At(p, 8, typeof(GetDisplay)))(p, 0, out desktop) < 0) {
                throw new InvalidOperationException("No default display");
            }
            var result = new List<string>();
            result.Add(desktop.width + "x" + desktop.height);
            var get = (GetMode)At(p, 7, typeof(GetMode));
            var count = (Count)At(p, 6, typeof(Count));
            uint n = count(p, 0, desktop.format);
            if (n > 16384) {
                throw new InvalidOperationException("Unexpected mode count");
            }
            var unique = new SortedSet<string>(StringComparer.Ordinal);
            for (uint i = 0; i < n; i++) {
                Mode m;
                if (get(p, 0, desktop.format, i, out m) >= 0) {
                    unique.Add(m.width + "x" + m.height);
                }
            }
            result.AddRange(unique);
            return result.ToArray();
        } finally {
            ((Release)At(p, 2, typeof(Release)))(p);
        }
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern SafeFileHandle CreateFile(
        string name, uint access, uint share, IntPtr sa, uint disposition, uint flags, IntPtr template);

    public static int DirectoryCreateAccess(string path) {
        // Ask Windows to open the existing directory with FILE_ADD_FILE, not to create a file.
        using (var h = CreateFile(path, 2, 7, IntPtr.Zero, 3, 0x02000000, IntPtr.Zero)) {
            return h.IsInvalid ? Marshal.GetLastWin32Error() : 0;
        }
    }
}
'@
function Enable-Native {
    if (!('KritikaOfflineDisplay' -as [type])) {
        Add-Type -TypeDefinition $native -ErrorAction Stop
    }
}

function Option-Values([byte[]]$Bytes) {
    if ($Bytes.Length -lt 4 -or $Bytes[0] -ne 255 -or $Bytes[1] -ne 254) {
        throw 'Not UTF-16LE with BOM.'
    }
    $enc = New-Object Text.UnicodeEncoding($false, $true, $true)
    $x = Parse-XmlText ($enc.GetString($Bytes, 2, $Bytes.Length - 2))
    if ($x.SelectNodes('/allm/Option').Count -ne 1) {
        throw 'Expected a unique option root.'
    }
    $res = One-Value $x '/allm/Option/Resolution'
    $mode = One-Value $x '/allm/Option/ScreenMode'
    if ($res -notmatch '^\(\s*([1-9]\d{0,4})\s*,\s*([1-9]\d{0,4})\s*\)$') {
        throw 'Malformed resolution.'
    }
    return [pscustomobject]@{
        width = [int]$Matches[1]
        height = [int]$Matches[2]
        mode = $mode
    }
}
function Display-Result($opt, [string[]]$Modes) {
    if (!$Modes.Count -or $Modes[0] -notmatch '^(\d+)x(\d+)$') {
        return 'unknown'
    }
    $dw = [int]$Matches[1]
    $dh = [int]$Matches[2]
    $id = ([string]$opt.width) + 'x' + $opt.height
    if ($opt.mode -eq '0') {
        if ($opt.width -gt $dw -or $opt.height -gt $dh) {
            return 'fail'
        }
        return 'pass'
    }
    if ($opt.mode -eq '1') {
        if ($Modes.Count -lt 2) {
            return 'unknown'
        }
        if ($Modes[1..($Modes.Length - 1)] -contains $id) {
            return 'pass'
        }
        return 'fail'
    }
    return 'unknown'
}
