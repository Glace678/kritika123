[CmdletBinding()]
param(
    [string]$ClientDir = '',
    [string]$ExeName = 'JFZR.exe',
    [ValidateSet('auto','xbox-wireless','dualsense-ps5','switch-pro','steam-deck','rog-ally','legion-go','ultrawide-21x9','super-ultrawide-32x9')]
    [string]$DeviceProfile = 'auto',
    [ValidateSet('safe-16x9','safe-21x9','native')]
    [string]$AspectStrategy = 'safe-16x9',
    [ValidateRange(0,16384)][int]$PhysicalWidth = 0,
    [ValidateRange(0,16384)][int]$PhysicalHeight = 0,
    [ValidateRange(0,500)][int]$DpiPercent = 0,
    [switch]$CheckOnly,
    [switch]$Apply,
    [switch]$Rollback,
    [switch]$Force,
    [switch]$DryRun,
    [switch]$HealLiveWindow,
    [ValidateRange(0,3600)][int]$WatchSeconds = 0,
    [switch]$SelfTest,
    [switch]$Json
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$script:AppCompatRegKey = 'HKCU:\Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers'
$script:JournalFileName = '.p5-display-dpi-guard-journal.json'

function Assert-NoReparsePoint([string]$LiteralTarget) {
    $full = [IO.Path]::GetFullPath($LiteralTarget)
    $cursor = $full
    while (![string]::IsNullOrEmpty($cursor)) {
        if (Test-Path -LiteralPath $cursor) {
            $item = Get-Item -LiteralPath $cursor -Force
            if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
                throw ('Refusing symlink or reparse point: ' + $cursor)
            }
        }
        $parent = [IO.Path]::GetDirectoryName($cursor)
        if ($parent -eq $cursor) { break }
        $cursor = $parent
    }
    return $full
}

function Get-BytesSha256Hex([byte[]]$Data) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $hashBytes = $sha.ComputeHash($Data)
    } finally {
        $sha.Dispose()
    }
    $sb = New-Object Text.StringBuilder
    foreach ($b in $hashBytes) {
        $null = $sb.Append($b.ToString('x2'))
    }
    return $sb.ToString()
}

function Write-BytesAtomically([string]$TargetPath, [byte[]]$Data) {
    $safeTarget = Assert-NoReparsePoint $TargetPath
    $dir = [IO.Path]::GetDirectoryName($safeTarget)
    if (!(Test-Path -LiteralPath $dir -PathType Container)) {
        $null = [IO.Directory]::CreateDirectory($dir)
    }
    $tmp = Join-Path $dir ('.' + [IO.Path]::GetFileName($safeTarget) + '.' + [Guid]::NewGuid().ToString('N') + '.tmp')
    $prior = $tmp + '.previous'
    try {
        [IO.File]::WriteAllBytes($tmp, $Data)
        if (Test-Path -LiteralPath $safeTarget -PathType Leaf) {
            [IO.File]::Replace($tmp, $safeTarget, $prior)
            if (Test-Path -LiteralPath $prior -PathType Leaf) {
                [IO.File]::Delete($prior)
            }
        } else {
            [IO.File]::Move($tmp, $safeTarget)
        }
    } finally {
        if (Test-Path -LiteralPath $tmp -PathType Leaf) {
            try { [IO.File]::Delete($tmp) } catch {}
        }
        if (Test-Path -LiteralPath $prior -PathType Leaf) {
            try { [IO.File]::Delete($prior) } catch {}
        }
    }
}

function Read-SafeXmlDocument([string]$XmlPath, [string]$ExpectedRoot) {
    $safePath = Assert-NoReparsePoint $XmlPath
    $doc = New-Object System.Xml.XmlDocument
    $doc.PreserveWhitespace = $true
    $doc.XmlResolver = $null
    $settings = New-Object System.Xml.XmlReaderSettings
    $settings.DtdProcessing = [Xml.DtdProcessing]::Prohibit
    $settings.XmlResolver = $null
    $settings.MaxCharactersInDocument = 33554432
    $reader = [Xml.XmlReader]::Create($safePath, $settings)
    try {
        $doc.Load($reader)
    } finally {
        $reader.Dispose()
    }
    if ($null -eq $doc.DocumentElement -or $doc.DocumentElement.Name -cne $ExpectedRoot) {
        throw ('Expected <' + $ExpectedRoot + '> root in ' + $safePath)
    }
    return ,$doc
}

function Merge-AppCompatLayerValue([string]$ExistingValue, [string]$RequiredFlag) {
    $tokens = New-Object System.Collections.Generic.List[string]
    if (![string]::IsNullOrWhiteSpace($ExistingValue)) {
        foreach ($part in ($ExistingValue -split '\s+')) {
            if (![string]::IsNullOrWhiteSpace($part) -and $part -ne '~') {
                $already = $false
                foreach ($t in $tokens) {
                    if ($t.Equals($part, [StringComparison]::OrdinalIgnoreCase)) {
                        $already = $true
                        break
                    }
                }
                if (!$already) {
                    $tokens.Add($part)
                }
            }
        }
    }
    $hasFlag = $false
    foreach ($t in $tokens) {
        if ($t.Equals($RequiredFlag, [StringComparison]::OrdinalIgnoreCase)) {
            $hasFlag = $true
            break
        }
    }
    if (!$hasFlag) {
        $tokens.Add($RequiredFlag)
    }
    return ('~ ' + [string]::Join(' ', $tokens.ToArray()))
}

function Test-AppCompatHasFlag([string]$LayerValue, [string]$RequiredFlag) {
    if ([string]::IsNullOrWhiteSpace($LayerValue)) {
        return $false
    }
    foreach ($part in ($LayerValue -split '\s+')) {
        $norm = $part.TrimStart('~')
        if (![string]::IsNullOrEmpty($norm) -and $norm.Equals($RequiredFlag, [StringComparison]::OrdinalIgnoreCase)) {
            return $true
        }
    }
    return $false
}

function Get-ScaleformViewportPlan([int]$PhysW, [int]$PhysH, [int]$DpiPct, [bool]$IsHighDpiAware, [string]$Strategy, [string]$ProfileHint) {
    if ($PhysW -lt 640 -or $PhysH -lt 480) {
        throw ('Invalid physical display resolution: ' + $PhysW + 'x' + $PhysH)
    }
    if ($DpiPct -lt 100) {
        $DpiPct = 100
    }
    $ratio = [double]$PhysW / [double]$PhysH
    $aspectClass = '16:9'
    if ($ratio -ge 3.10) {
        $aspectClass = '32:9'
    } elseif ($ratio -ge 2.10) {
        $aspectClass = '21:9'
    } elseif ($ratio -ge 1.55 -and $ratio -le 1.66) {
        $aspectClass = '16:10'
    }

    $renderW = $PhysW
    $renderH = $PhysH
    $recommendedFov = 45
    $recommendedUiScale = 1.0

    if ($ProfileHint -eq 'steam-deck' -or $ProfileHint -eq 'rog-ally') {
        $recommendedUiScale = 1.15
    } elseif ($ProfileHint -eq 'legion-go') {
        $recommendedUiScale = 1.10
    }

    if ($aspectClass -eq '32:9') {
        if ($Strategy -eq 'safe-16x9') {
            $renderH = $PhysH
            $renderW = [int][Math]::Round(([double]$PhysH * 16.0) / 9.0)
            if (($renderW % 2) -ne 0) { $renderW = $renderW + 1 }
            $recommendedFov = 45
        } elseif ($Strategy -eq 'safe-21x9') {
            $renderH = $PhysH
            if ($PhysH -eq 1440) {
                $renderW = 3440
            } else {
                $renderW = [int][Math]::Round(([double]$PhysH * 21.5) / 9.0)
                if (($renderW % 2) -ne 0) { $renderW = $renderW + 1 }
            }
            $recommendedFov = 45
        } else {
            $renderW = $PhysW
            $renderH = $PhysH
            $recommendedFov = 45
        }
    } elseif ($aspectClass -eq '21:9') {
        if ($Strategy -eq 'safe-16x9') {
            $renderH = $PhysH
            $renderW = [int][Math]::Round(([double]$PhysH * 16.0) / 9.0)
            if (($renderW % 2) -ne 0) { $renderW = $renderW + 1 }
            $recommendedFov = 45
        } else {
            $renderW = $PhysW
            $renderH = $PhysH
            $recommendedFov = 45
        }
    } elseif ($aspectClass -eq '16:10') {
        if ($Strategy -eq 'safe-16x9') {
            $renderW = $PhysW
            $renderH = [int][Math]::Round(([double]$PhysW * 9.0) / 16.0)
            if (($renderH % 2) -ne 0) { $renderH = $renderH + 1 }
            $recommendedFov = 45
        } else {
            $renderW = $PhysW
            $renderH = $PhysH
            $recommendedFov = 48
        }
    }

    $offsetX = [int][Math]::Floor(([double]($PhysW - $renderW)) / 2.0)
    $offsetY = [int][Math]::Floor(([double]($PhysH - $renderH)) / 2.0)

    # Scaleform Main.swf (1600x720 NO_SCALE + TL) & Allm.NewConstraints(1920, 1080) exact simulation
    $rx = [double]$renderW / 1920.0
    $ry = [double]$renderH / 1080.0
    $s = [Math]::Min($rx, $ry)
    $bgRenderedW = [Math]::Round(1920.0 * $s, 2)
    $bgRenderedH = [Math]::Round(1080.0 * $s, 2)
    $unmaskedRightPx = [Math]::Round([double]$renderW - $bgRenderedW, 2)
    $unmaskedBottomPx = [Math]::Round([double]$renderH - $bgRenderedH, 2)

    # QuickSlot bar (origX=560, origY=960, origW=800, origH=110) hits RIGHT anchor in getAnchor (560 < 560 is false)
    $qbW1 = 800.0 * $s
    $qbWu = $qbW1 * $recommendedUiScale
    $qbXBase = [double]$renderW - ((1920.0 - 1360.0) * $rx) - $qbW1
    $qbRatioX = 0.0
    if (([double]$renderW - $qbW1) -ne 0.0) {
        $qbRatioX = $qbXBase / ([double]$renderW - $qbW1)
    }
    $qbFinalX = [Math]::Floor($qbXBase - ($qbRatioX * ($qbWu - $qbW1)))
    $qbIdealCenterX = ([double]$renderW - $qbWu) / 2.0
    $qbCenterShiftPx = [Math]::Round($qbFinalX - $qbIdealCenterX, 2)

    # DWM DPI virtualization hotspot drift at bottom-right corner
    $dwmScale = 1.0
    if (!$IsHighDpiAware) {
        $dwmScale = [double]$DpiPct / 100.0
    }
    $driftX = [Math]::Round([double]$renderW * (1.0 - (1.0 / $dwmScale)), 2)
    $driftY = [Math]::Round([double]$renderH * (1.0 - (1.0 / $dwmScale)), 2)

    $vfovRad = ([double]$recommendedFov * [Math]::PI) / 180.0
    $hfovRad = 2.0 * [Math]::Atan([Math]::Tan($vfovRad / 2.0) * ([double]$renderW / [double]$renderH))
    $hfovDeg = [Math]::Round(($hfovRad * 180.0) / [Math]::PI, 2)

    return [ordered]@{
        physical_width = $PhysW
        physical_height = $PhysH
        aspect_class = $aspectClass
        aspect_strategy = $Strategy
        dpi_percent = $DpiPct
        high_dpi_aware = $IsHighDpiAware
        render_width = $renderW
        render_height = $renderH
        borderless_offset_x = $offsetX
        borderless_offset_y = $offsetY
        recommended_camera_fov = $recommendedFov
        horizontal_fov_deg = $hfovDeg
        recommended_ui_scale = $recommendedUiScale
        scaleform_scale_s = [Math]::Round($s, 6)
        unmasked_backdrop_right_px = $unmaskedRightPx
        unmasked_backdrop_bottom_px = $unmaskedBottomPx
        quickslot_asymmetric_shift_px = $qbCenterShiftPx
        mouse_hotspot_drift_bottom_right_px = @($driftX, $driftY)
    }
}

function Initialize-Win32DisplayInterop {
    if ('KritikaP5DisplayNative' -as [type]) {
        return
    }
    $csSource = @'
using System;
using System.Runtime.InteropServices;

public static class KritikaP5DisplayNative {
    public const int HORZRES = 8;
    public const int DESKTOPVERTRES = 117;
    public const int DESKTOPHORZRES = 118;
    public const int LOGPIXELSX = 88;
    public const int GWL_STYLE = -16;
    public const int GWL_EXSTYLE = -20;
    public const int WS_CAPTION = 0x00C00000;
    public const int WS_THICKFRAME = 0x00040000;
    public const int WS_MINIMIZEBOX = 0x00020000;
    public const int WS_MAXIMIZEBOX = 0x00010000;
    public const int WS_SYSMENU = 0x00080000;
    public const int WS_EX_WINDOWEDGE = 0x00000100;
    public const int WS_EX_CLIENTEDGE = 0x00000200;
    public const uint SWP_NOZORDER = 0x0004;
    public const uint SWP_NOACTIVATE = 0x0010;
    public const uint SWP_FRAMECHANGED = 0x0020;

    [DllImport("user32.dll")]
    public static extern bool SetProcessDPIAware();

    [DllImport("user32.dll")]
    public static extern IntPtr GetDC(IntPtr hWnd);

    [DllImport("user32.dll")]
    public static extern int ReleaseDC(IntPtr hWnd, IntPtr hDC);

    [DllImport("gdi32.dll")]
    public static extern int GetDeviceCaps(IntPtr hdc, int nIndex);

    [DllImport("user32.dll", SetLastError = true)]
    public static extern int GetWindowLong(IntPtr hWnd, int nIndex);

    [DllImport("user32.dll", SetLastError = true)]
    public static extern int SetWindowLong(IntPtr hWnd, int nIndex, int dwNewLong);

    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);
}
'@
    Add-Type -TypeDefinition $csSource -Language CSharp
}

function Get-HostDisplayMetrics([int]$OverrideW, [int]$OverrideH, [int]$OverrideDpi, [string]$ProfileHint) {
    if ($OverrideW -gt 0 -and $OverrideH -gt 0) {
        $dpi = $OverrideDpi
        if ($dpi -le 0) { $dpi = 100 }
        return [ordered]@{ width = $OverrideW; height = $OverrideH; dpi_percent = $dpi; source = 'explicit-override' }
    }

    if ($ProfileHint -eq 'xbox-wireless' -or $ProfileHint -eq 'dualsense-ps5') {
        if ($OverrideW -le 0) { $OverrideW = 3840; $OverrideH = 2160 }
        if ($OverrideDpi -le 0) { $OverrideDpi = 150 }
    } elseif ($ProfileHint -eq 'steam-deck') {
        if ($OverrideW -le 0) { $OverrideW = 1280; $OverrideH = 800 }
        if ($OverrideDpi -le 0) { $OverrideDpi = 100 }
    } elseif ($ProfileHint -eq 'rog-ally') {
        if ($OverrideW -le 0) { $OverrideW = 1920; $OverrideH = 1080 }
        if ($OverrideDpi -le 0) { $OverrideDpi = 150 }
    } elseif ($ProfileHint -eq 'legion-go') {
        if ($OverrideW -le 0) { $OverrideW = 2560; $OverrideH = 1600 }
        if ($OverrideDpi -le 0) { $OverrideDpi = 200 }
    } elseif ($ProfileHint -eq 'switch-pro') {
        if ($OverrideW -le 0) { $OverrideW = 1920; $OverrideH = 1080 }
        if ($OverrideDpi -le 0) { $OverrideDpi = 100 }
    } elseif ($ProfileHint -eq 'ultrawide-21x9') {
        if ($OverrideW -le 0) { $OverrideW = 3440; $OverrideH = 1440 }
        if ($OverrideDpi -le 0) { $OverrideDpi = 100 }
    } elseif ($ProfileHint -eq 'super-ultrawide-32x9') {
        if ($OverrideW -le 0) { $OverrideW = 5120; $OverrideH = 1440 }
        if ($OverrideDpi -le 0) { $OverrideDpi = 100 }
    }

    if ($OverrideW -gt 0 -and $OverrideH -gt 0) {
        return [ordered]@{ width = $OverrideW; height = $OverrideH; dpi_percent = $OverrideDpi; source = ('profile-' + $ProfileHint) }
    }

    Initialize-Win32DisplayInterop
    try { $null = [KritikaP5DisplayNative]::SetProcessDPIAware() } catch {}
    $hdc = [KritikaP5DisplayNative]::GetDC([IntPtr]::Zero)
    if ($hdc -eq [IntPtr]::Zero) {
        throw 'Unable to acquire desktop DC via user32!GetDC.'
    }
    try {
        $physW = [KritikaP5DisplayNative]::GetDeviceCaps($hdc, [KritikaP5DisplayNative]::DESKTOPHORZRES)
        $physH = [KritikaP5DisplayNative]::GetDeviceCaps($hdc, [KritikaP5DisplayNative]::DESKTOPVERTRES)
        $horzRes = [KritikaP5DisplayNative]::GetDeviceCaps($hdc, [KritikaP5DisplayNative]::HORZRES)
        $logPixelsX = [KritikaP5DisplayNative]::GetDeviceCaps($hdc, [KritikaP5DisplayNative]::LOGPIXELSX)
    } finally {
        $null = [KritikaP5DisplayNative]::ReleaseDC([IntPtr]::Zero, $hdc)
    }
    if ($physW -le 0 -or $physH -le 0) {
        Add-Type -AssemblyName System.Windows.Forms
        $bounds = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
        $physW = $bounds.Width
        $physH = $bounds.Height
    }
    $dpiPct = $OverrideDpi
    if ($dpiPct -le 0) {
        if ($logPixelsX -gt 96) {
            $dpiPct = [int][Math]::Round(([double]$logPixelsX * 100.0) / 96.0)
        } elseif ($horzRes -gt 0 -and $physW -gt $horzRes) {
            $dpiPct = [int][Math]::Round(([double]$physW * 100.0) / [double]$horzRes)
        } elseif ($logPixelsX -gt 0) {
            $dpiPct = [int][Math]::Round(([double]$logPixelsX * 100.0) / 96.0)
        } else {
            $dpiPct = 100
        }
    }
    return [ordered]@{ width = $physW; height = $physH; dpi_percent = $dpiPct; source = 'win32-gdi-dpiaware' }
}

function Update-ClientOptionAndSystemConfig([string]$DirPath, [int]$RenderW, [int]$RenderH, [int]$CameraFov, [bool]$IsDryRun, [hashtable]$JournalRecord) {
    $safeDir = Assert-NoReparsePoint $DirPath
    $optPath = Join-Path $safeDir 'option.xml'
    $sysPath = Join-Path $safeDir 'systemconfig.xml'

    $optExisted = Test-Path -LiteralPath $optPath -PathType Leaf
    $optOrigBytes = $null
    if ($optExisted) {
        $optOrigBytes = [IO.File]::ReadAllBytes($optPath)
        $optDoc = Read-SafeXmlDocument $optPath 'allm'
    } else {
        $optDoc = New-Object System.Xml.XmlDocument
        $optDoc.PreserveWhitespace = $true
        $optDoc.LoadXml('<allm version="(0,0)"><Option type="Option" version="(1,0)"></Option></allm>')
    }

    $optParent = $optDoc.SelectSingleNode('/allm/Option')
    if ($null -eq $optParent) {
        throw 'Expected /allm/Option node in option.xml.'
    }
    $optChanged = !$optExisted
    $specs = @(
        @('Resolution', 'int2', ('(' + $RenderW + ', ' + $RenderH + ' )')),
        @('ScreenMode', 'uint32', '0')
    )
    foreach ($spec in $specs) {
        $nodes = $optParent.SelectNodes($spec[0])
        if ($nodes.Count -gt 1) {
            throw ('Ambiguous duplicate option node: ' + $spec[0])
        }
        if ($nodes.Count -eq 0) {
            $node = $optDoc.CreateElement($spec[0])
            $null = $optParent.AppendChild($node)
            $optChanged = $true
        } else {
            $node = $nodes.Item(0)
        }
        if ($node.GetAttribute('type') -cne $spec[1] -or $node.GetAttribute('value') -cne $spec[2]) {
            $node.SetAttribute('type', $spec[1])
            $node.SetAttribute('value', $spec[2])
            $optChanged = $true
        }
    }

    $sysExisted = Test-Path -LiteralPath $sysPath -PathType Leaf
    $sysOrigBytes = $null
    $sysChanged = $false
    $sysDoc = $null
    $sysHasUtf8Bom = $false
    if ($sysExisted) {
        $sysOrigBytes = [IO.File]::ReadAllBytes($sysPath)
        if ($sysOrigBytes.Length -ge 3 -and $sysOrigBytes[0] -eq 239 -and $sysOrigBytes[1] -eq 187 -and $sysOrigBytes[2] -eq 191) {
            $sysHasUtf8Bom = $true
        }
        $sysDoc = Read-SafeXmlDocument $sysPath 'config'
        $sysUpdates = @(
            @('Gamepad', 'enable', 'true'),
            @('camera', 'fov', [string]$CameraFov)
        )
        foreach ($upd in $sysUpdates) {
            $secNode = $sysDoc.SelectSingleNode('/config/' + $upd[0])
            if ($null -eq $secNode) {
                $secNode = $sysDoc.CreateElement($upd[0])
                $null = $sysDoc.DocumentElement.AppendChild($secNode)
                $sysChanged = $true
            }
            $leafNode = $secNode.SelectSingleNode($upd[1])
            if ($null -eq $leafNode) {
                $leafNode = $sysDoc.CreateElement($upd[1])
                $null = $secNode.AppendChild($leafNode)
                $sysChanged = $true
            }
            if ($leafNode.GetAttribute('value') -cne $upd[2]) {
                $leafNode.SetAttribute('value', $upd[2])
                $sysChanged = $true
            }
        }
    }

    if (!$IsDryRun) {
        if ($optChanged) {
            if (!$JournalRecord['files'].ContainsKey('option.xml')) {
                if ($optExisted) {
                    $bakOpt = Join-Path $safeDir 'option.xml.before-p5-dpi.bak'
                    Write-BytesAtomically $bakOpt $optOrigBytes
                    $JournalRecord['files']['option.xml'] = [ordered]@{
                        existed = $true
                        backup = 'option.xml.before-p5-dpi.bak'
                        orig_sha256 = (Get-BytesSha256Hex $optOrigBytes)
                    }
                } else {
                    $JournalRecord['files']['option.xml'] = [ordered]@{
                        existed = $false
                        backup = ''
                        orig_sha256 = ''
                    }
                }
            }
            $ms = New-Object IO.MemoryStream
            try {
                $ws = New-Object Xml.XmlWriterSettings
                $ws.Encoding = New-Object Text.UnicodeEncoding($false, $true)
                $ws.Indent = $false
                $ws.NewLineHandling = [Xml.NewLineHandling]::None
                $ws.OmitXmlDeclaration = !($optDoc.FirstChild -is [Xml.XmlDeclaration])
                $xw = [Xml.XmlWriter]::Create($ms, $ws)
                try {
                    $optDoc.Save($xw)
                } finally {
                    $xw.Dispose()
                }
                $newOptBytes = $ms.ToArray()
            } finally {
                $ms.Dispose()
            }
            Write-BytesAtomically $optPath $newOptBytes
            $null = Read-SafeXmlDocument $optPath 'allm'
            $JournalRecord['files']['option.xml']['applied_sha256'] = (Get-BytesSha256Hex $newOptBytes)
        }

        if ($sysChanged -and $null -ne $sysDoc) {
            if (!$JournalRecord['files'].ContainsKey('systemconfig.xml')) {
                $bakSys = Join-Path $safeDir 'systemconfig.xml.before-p5-dpi.bak'
                Write-BytesAtomically $bakSys $sysOrigBytes
                $JournalRecord['files']['systemconfig.xml'] = [ordered]@{
                    existed = $true
                    backup = 'systemconfig.xml.before-p5-dpi.bak'
                    orig_sha256 = (Get-BytesSha256Hex $sysOrigBytes)
                }
            }
            $msSys = New-Object IO.MemoryStream
            try {
                $wsSys = New-Object Xml.XmlWriterSettings
                $wsSys.Encoding = New-Object Text.UTF8Encoding($sysHasUtf8Bom)
                $wsSys.Indent = $false
                $wsSys.NewLineHandling = [Xml.NewLineHandling]::None
                $wsSys.OmitXmlDeclaration = !($sysDoc.FirstChild -is [Xml.XmlDeclaration])
                $xwSys = [Xml.XmlWriter]::Create($msSys, $wsSys)
                try {
                    $sysDoc.Save($xwSys)
                } finally {
                    $xwSys.Dispose()
                }
                $newSysBytes = $msSys.ToArray()
            } finally {
                $msSys.Dispose()
            }
            Write-BytesAtomically $sysPath $newSysBytes
            $null = Read-SafeXmlDocument $sysPath 'config'
            $JournalRecord['files']['systemconfig.xml']['applied_sha256'] = (Get-BytesSha256Hex $newSysBytes)
        }
    }

    return [ordered]@{
        option_changed = $optChanged
        systemconfig_changed = $sysChanged
    }
}

function Invoke-LiveWindowBorderlessHeal([string]$ProcBaseName, [int]$OffsetX, [int]$OffsetY, [int]$RenderW, [int]$RenderH, [int]$LoopSeconds) {
    Initialize-Win32DisplayInterop
    $borderMask = [KritikaP5DisplayNative]::WS_CAPTION -bor [KritikaP5DisplayNative]::WS_THICKFRAME -bor [KritikaP5DisplayNative]::WS_MINIMIZEBOX -bor [KritikaP5DisplayNative]::WS_MAXIMIZEBOX -bor [KritikaP5DisplayNative]::WS_SYSMENU
    $exBorderMask = [KritikaP5DisplayNative]::WS_EX_WINDOWEDGE -bor [KritikaP5DisplayNative]::WS_EX_CLIENTEDGE
    $swpFlags = [KritikaP5DisplayNative]::SWP_NOZORDER -bor [KritikaP5DisplayNative]::SWP_NOACTIVATE -bor [KritikaP5DisplayNative]::SWP_FRAMECHANGED
    $deadline = (Get-Date).AddSeconds([Math]::Max(0, $LoopSeconds))
    $healedCount = 0

    while ($true) {
        $procs = @(Get-Process -Name $ProcBaseName -ErrorAction SilentlyContinue)
        foreach ($p in $procs) {
            if ($p.MainWindowHandle -ne [IntPtr]::Zero) {
                $hwnd = $p.MainWindowHandle
                $curStyle = [KritikaP5DisplayNative]::GetWindowLong($hwnd, [KritikaP5DisplayNative]::GWL_STYLE)
                $newStyle = $curStyle -band (-bnot $borderMask)
                if ($newStyle -ne $curStyle) {
                    $null = [KritikaP5DisplayNative]::SetWindowLong($hwnd, [KritikaP5DisplayNative]::GWL_STYLE, $newStyle)
                }
                $curExStyle = [KritikaP5DisplayNative]::GetWindowLong($hwnd, [KritikaP5DisplayNative]::GWL_EXSTYLE)
                $newExStyle = $curExStyle -band (-bnot $exBorderMask)
                if ($newExStyle -ne $curExStyle) {
                    $null = [KritikaP5DisplayNative]::SetWindowLong($hwnd, [KritikaP5DisplayNative]::GWL_EXSTYLE, $newExStyle)
                }
                $ok = [KritikaP5DisplayNative]::SetWindowPos($hwnd, [IntPtr]::Zero, $OffsetX, $OffsetY, $RenderW, $RenderH, $swpFlags)
                if ($ok) {
                    $healedCount = $healedCount + 1
                }
            }
        }
        if ((Get-Date) -ge $deadline -or $LoopSeconds -le 0) {
            break
        }
        Start-Sleep -Milliseconds 1000
    }
    return $healedCount
}

function Invoke-OfflineSelfTest {
    $p4kUnfixed = Get-ScaleformViewportPlan 3840 2160 150 $false 'safe-16x9' 'xbox-wireless'
    if ($p4kUnfixed.mouse_hotspot_drift_bottom_right_px[0] -ne 1280.0 -or $p4kUnfixed.mouse_hotspot_drift_bottom_right_px[1] -ne 720.0) {
        throw '4K 150% DPI unfixed drift assertion failed.'
    }
    $p4kHealed = Get-ScaleformViewportPlan 3840 2160 150 $true 'safe-16x9' 'xbox-wireless'
    if ($p4kHealed.mouse_hotspot_drift_bottom_right_px[0] -ne 0.0 -or $p4kHealed.mouse_hotspot_drift_bottom_right_px[1] -ne 0.0) {
        throw '4K 150% DPI healed drift assertion failed.'
    }
    $p32x9Native = Get-ScaleformViewportPlan 5120 1440 100 $true 'native' 'super-ultrawide-32x9'
    if ($p32x9Native.unmasked_backdrop_right_px -ne 2560.0) {
        throw '32:9 native unmasked backdrop gap assertion failed.'
    }
    $p32x9Safe = Get-ScaleformViewportPlan 5120 1440 100 $true 'safe-16x9' 'super-ultrawide-32x9'
    if ($p32x9Safe.render_width -ne 2560 -or $p32x9Safe.borderless_offset_x -ne 1280 -or $p32x9Safe.unmasked_backdrop_right_px -ne 0.0) {
        throw '32:9 safe-16x9 viewport centering assertion failed.'
    }
    $pDeckSafe = Get-ScaleformViewportPlan 1280 800 100 $true 'safe-16x9' 'steam-deck'
    if ($pDeckSafe.render_height -ne 720 -or $pDeckSafe.borderless_offset_y -ne 40) {
        throw 'Steam Deck 16:10 safe-16x9 Y+40 centering assertion failed.'
    }
    $mergedLayer = Merge-AppCompatLayerValue '~ DISABLEDXMAXIMIZEDWINDOWEDMODE' 'HIGHDPIAWARE'
    if ($mergedLayer -cne '~ DISABLEDXMAXIMIZEDWINDOWEDMODE HIGHDPIAWARE') {
        throw ('AppCompat token merge failed: ' + $mergedLayer)
    }
    if (!(Test-AppCompatHasFlag 'HIGHDPIAWARE' 'HIGHDPIAWARE') -or !(Test-AppCompatHasFlag '~HIGHDPIAWARE' 'HIGHDPIAWARE')) {
        throw 'AppCompat HIGHDPIAWARE normalization check failed.'
    }

    $tmpDir = Join-Path ([IO.Path]::GetTempPath()) ('kritika-p5-dpi-selftest-' + [Guid]::NewGuid().ToString('N'))
    $null = [IO.Directory]::CreateDirectory($tmpDir)
    try {
        $optFile = Join-Path $tmpDir 'option.xml'
        $sysFile = Join-Path $tmpDir 'systemconfig.xml'
        $utf16Bom = New-Object Text.UnicodeEncoding($false, $true)
        [IO.File]::WriteAllText($optFile, '<?xml version="1.0" encoding="utf-16"?><allm><Option><KeepMe value="1" /></Option></allm>', $utf16Bom)
        [IO.File]::WriteAllText($sysFile, '<config><autologin><id value="keep-secret" /></autologin></config>', (New-Object Text.UTF8Encoding($false)))
        $origOptBytes = [IO.File]::ReadAllBytes($optFile)
        $origSysBytes = [IO.File]::ReadAllBytes($sysFile)

        $journal = @{ version = 1; files = @{} }
        $u1 = Update-ClientOptionAndSystemConfig $tmpDir 2560 1440 45 $false $journal
        if (!$u1.option_changed -or !$u1.systemconfig_changed) {
            throw 'SelfTest initial apply did not report changes.'
        }
        $afterOptBytes = [IO.File]::ReadAllBytes($optFile)
        if ($afterOptBytes[0] -ne 255 -or $afterOptBytes[1] -ne 254) {
            throw 'SelfTest option.xml lost UTF-16LE BOM.'
        }
        $u2 = Update-ClientOptionAndSystemConfig $tmpDir 2560 1440 45 $false $journal
        if ($u2.option_changed -or $u2.systemconfig_changed) {
            throw 'SelfTest second apply was not idempotent.'
        }
        [IO.File]::WriteAllBytes($optFile, [IO.File]::ReadAllBytes((Join-Path $tmpDir 'option.xml.before-p5-dpi.bak')))
        [IO.File]::WriteAllBytes($sysFile, [IO.File]::ReadAllBytes((Join-Path $tmpDir 'systemconfig.xml.before-p5-dpi.bak')))
        if ((Get-BytesSha256Hex ([IO.File]::ReadAllBytes($optFile))) -ne (Get-BytesSha256Hex $origOptBytes)) {
            throw 'SelfTest option.xml backup hash mismatch.'
        }
        if ((Get-BytesSha256Hex ([IO.File]::ReadAllBytes($sysFile))) -ne (Get-BytesSha256Hex $origSysBytes)) {
            throw 'SelfTest systemconfig.xml backup hash mismatch.'
        }
    } finally {
        if (Test-Path -LiteralPath $tmpDir -PathType Container) {
            Remove-Item -LiteralPath $tmpDir -Recurse -Force
        }
    }

    return [ordered]@{
        self_test = $true
        ok = $true
        verified = @(
            '4K_150pct_DPI_hotspot_drift_1280x720_to_0x0',
            '32x9_5120x1440_safe16x9_2560x1440_offset_X1280',
            '16x10_1280x800_safe16x9_1280x720_offset_Y40',
            'AppCompat_HIGHDPIAWARE_non_destructive_token_merge',
            'UTF16LE_BOM_option_xml_and_systemconfig_idempotent_patch'
        )
    }
}

if ($SelfTest) {
    $st = Invoke-OfflineSelfTest
    if ($Json) {
        Write-Output ($st | ConvertTo-Json -Depth 6)
    } else {
        Write-Output 'PASS: p5_display_dpi_guard.ps1 SelfTest passed.'
    }
    return
}

if ([string]::IsNullOrWhiteSpace($ClientDir)) {
    $repoRoot = Split-Path -Parent $PSScriptRoot
    $ClientDir = Join-Path $repoRoot 'kritika_test'
}
$ClientDir = Assert-NoReparsePoint $ClientDir
$exeFullPath = Join-Path $ClientDir $ExeName
$journalPath = Join-Path $ClientDir $script:JournalFileName

if ($Rollback) {
    if (!(Test-Path -LiteralPath $journalPath -PathType Leaf)) {
        $rbOut = [ordered]@{ rolled_back = $false; reason = 'no_journal'; client_dir = $ClientDir }
        if ($Json) { Write-Output ($rbOut | ConvertTo-Json -Depth 6) } else { Write-Output 'ROLLBACK_NOOP (no journal found)' }
        return
    }
    $jObj = (Get-Content -LiteralPath $journalPath -Raw -Encoding UTF8) | ConvertFrom-Json
    $restoredItems = New-Object System.Collections.Generic.List[string]

    if ($null -ne $jObj.registry -and ![string]::IsNullOrWhiteSpace($jObj.registry.exe_path)) {
        $regExe = [string]$jObj.registry.exe_path
        if ([bool]$jObj.registry.existed) {
            if (!(Test-Path -LiteralPath $script:AppCompatRegKey)) {
                $null = New-Item -Path $script:AppCompatRegKey -Force
            }
            Set-ItemProperty -LiteralPath $script:AppCompatRegKey -Name $regExe -Value ([string]$jObj.registry.prior_value)
            $restoredItems.Add('HKCU_AppCompatFlags_restored')
        } else {
            if (Test-Path -LiteralPath $script:AppCompatRegKey) {
                $propObj = Get-ItemProperty -LiteralPath $script:AppCompatRegKey -ErrorAction SilentlyContinue
                if ($null -ne $propObj -and ($propObj.PSObject.Properties.Name -contains $regExe)) {
                    Remove-ItemProperty -LiteralPath $script:AppCompatRegKey -Name $regExe
                }
            }
            $restoredItems.Add('HKCU_AppCompatFlags_removed')
        }
    }

    if ($null -ne $jObj.files) {
        # Preflight current-file SHA-256 verification before overwriting or deleting anything
        foreach ($prop in $jObj.files.PSObject.Properties) {
            $fname = $prop.Name
            $meta = $prop.Value
            $targetFile = Join-Path $ClientDir $fname
            $appliedSha = ''
            if ($null -ne $meta.PSObject.Properties['applied_sha256'] -and $null -ne $meta.applied_sha256) {
                $appliedSha = [string]$meta.applied_sha256
            }
            $origSha = ''
            if ($null -ne $meta.PSObject.Properties['orig_sha256'] -and $null -ne $meta.orig_sha256) {
                $origSha = [string]$meta.orig_sha256
            }
            if (!$Force -and ![string]::IsNullOrEmpty($appliedSha) -and (Test-Path -LiteralPath $targetFile -PathType Leaf)) {
                $curSha = Get-BytesSha256Hex ([IO.File]::ReadAllBytes($targetFile))
                if ($curSha -cne $appliedSha -and $curSha -cne $origSha) {
                    throw ('Refusing rollback because ' + $fname + ' was modified after apply (sha256=' + $curSha + '). Pass -Force to overwrite.')
                }
            }
            if ([bool]$meta.existed) {
                $bakFile = Join-Path $ClientDir ([string]$meta.backup)
                if (!(Test-Path -LiteralPath $bakFile -PathType Leaf)) {
                    throw ('Missing rollback backup file: ' + $bakFile)
                }
                $bakBytes = [IO.File]::ReadAllBytes($bakFile)
                if ((Get-BytesSha256Hex $bakBytes) -cne $origSha) {
                    throw ('Backup SHA-256 mismatch for ' + $fname)
                }
            }
        }
        foreach ($prop in $jObj.files.PSObject.Properties) {
            $fname = $prop.Name
            $meta = $prop.Value
            $targetFile = Join-Path $ClientDir $fname
            if ([bool]$meta.existed) {
                $bakFile = Join-Path $ClientDir ([string]$meta.backup)
                $bakBytes = [IO.File]::ReadAllBytes($bakFile)
                Write-BytesAtomically $targetFile $bakBytes
                [IO.File]::Delete($bakFile)
                $restoredItems.Add($fname)
            } else {
                if (Test-Path -LiteralPath $targetFile -PathType Leaf) {
                    [IO.File]::Delete($targetFile)
                }
                $restoredItems.Add(('deleted:' + $fname))
            }
        }
    }

    [IO.File]::Delete($journalPath)
    $rbRes = [ordered]@{ rolled_back = $true; restored = $restoredItems.ToArray(); client_dir = $ClientDir }
    if ($Json) { Write-Output ($rbRes | ConvertTo-Json -Depth 6) } else { Write-Output ('ROLLED_BACK: ' + [string]::Join(', ', $restoredItems.ToArray())) }
    return
}

$metrics = Get-HostDisplayMetrics $PhysicalWidth $PhysicalHeight $DpiPercent $DeviceProfile
$currentLayerVal = ''
$regExisted = $false
if (Test-Path -LiteralPath $script:AppCompatRegKey) {
    $regProps = Get-ItemProperty -LiteralPath $script:AppCompatRegKey -ErrorAction SilentlyContinue
    if ($null -ne $regProps -and ($regProps.PSObject.Properties.Name -contains $exeFullPath)) {
        $regExisted = $true
        $currentLayerVal = [string]$regProps.$exeFullPath
    }
}
$hasHighDpiFlag = Test-AppCompatHasFlag $currentLayerVal 'HIGHDPIAWARE'
$targetHighDpiState = $hasHighDpiFlag
if ($Apply -or $DryRun) {
    $targetHighDpiState = $true
}

$planBefore = Get-ScaleformViewportPlan $metrics.width $metrics.height $metrics.dpi_percent $hasHighDpiFlag $AspectStrategy $DeviceProfile
$planTarget = Get-ScaleformViewportPlan $metrics.width $metrics.height $metrics.dpi_percent $targetHighDpiState $AspectStrategy $DeviceProfile

$regChanged = $false
$xmlResult = [ordered]@{ option_changed = $false; systemconfig_changed = $false }
$healedWindows = 0

if ($Apply -or $DryRun) {
    $desiredLayerVal = $currentLayerVal
    if (!$hasHighDpiFlag) {
        $desiredLayerVal = Merge-AppCompatLayerValue $currentLayerVal 'HIGHDPIAWARE'
        if ($desiredLayerVal -cne $currentLayerVal) {
            $regChanged = $true
        }
    }

    $journalData = @{
        version = 1
        registry = $null
        files = @{}
    }
    if ((Test-Path -LiteralPath $journalPath -PathType Leaf) -and !$DryRun) {
        $loadedJ = (Get-Content -LiteralPath $journalPath -Raw -Encoding UTF8) | ConvertFrom-Json
        if ($null -ne $loadedJ.registry) {
            $journalData['registry'] = [ordered]@{
                exe_path = [string]$loadedJ.registry.exe_path
                existed = [bool]$loadedJ.registry.existed
                prior_value = [string]$loadedJ.registry.prior_value
            }
        }
        if ($null -ne $loadedJ.files) {
            foreach ($fp in $loadedJ.files.PSObject.Properties) {
                $entry = [ordered]@{
                    existed = [bool]$fp.Value.existed
                    backup = [string]$fp.Value.backup
                    orig_sha256 = [string]$fp.Value.orig_sha256
                }
                if ($null -ne $fp.Value.PSObject.Properties['applied_sha256'] -and $null -ne $fp.Value.applied_sha256) {
                    $entry['applied_sha256'] = [string]$fp.Value.applied_sha256
                }
                $journalData['files'][$fp.Name] = $entry
            }
        }
    }

    if ($regChanged -and !$DryRun) {
        if ($null -eq $journalData['registry']) {
            $journalData['registry'] = [ordered]@{
                exe_path = $exeFullPath
                existed = $regExisted
                prior_value = $currentLayerVal
            }
        }
        if (!(Test-Path -LiteralPath $script:AppCompatRegKey)) {
            $null = New-Item -Path $script:AppCompatRegKey -Force
        }
        Set-ItemProperty -LiteralPath $script:AppCompatRegKey -Name $exeFullPath -Value $desiredLayerVal
        $hasHighDpiFlag = $true
    }

    if (Test-Path -LiteralPath $ClientDir -PathType Container) {
        $xmlResult = Update-ClientOptionAndSystemConfig $ClientDir $planTarget.render_width $planTarget.render_height $planTarget.recommended_camera_fov ([bool]$DryRun) $journalData
    }

    if (!$DryRun -and ($regChanged -or $xmlResult.option_changed -or $xmlResult.systemconfig_changed)) {
        $jJson = ($journalData | ConvertTo-Json -Depth 6)
        $jBytes = (New-Object Text.UTF8Encoding($false)).GetBytes($jJson + "`r`n")
        Write-BytesAtomically $journalPath $jBytes
    }
}

if ($HealLiveWindow -and !$DryRun -and !$CheckOnly) {
    $procStem = [IO.Path]::GetFileNameWithoutExtension($ExeName)
    $healedWindows = Invoke-LiveWindowBorderlessHeal $procStem $planTarget.borderless_offset_x $planTarget.borderless_offset_y $planTarget.render_width $planTarget.render_height $WatchSeconds
}

$report = [ordered]@{
    exe_path = $exeFullPath
    device_profile = $DeviceProfile
    display_metrics_source = $metrics.source
    appcompat_highdpiaware_active = $hasHighDpiFlag
    registry_changed = $regChanged
    option_changed = $xmlResult.option_changed
    systemconfig_changed = $xmlResult.systemconfig_changed
    live_windows_healed = $healedWindows
    dry_run = [bool]$DryRun
    check_only = [bool]$CheckOnly
    before_plan = $planBefore
    target_plan = $planTarget
}

if ($Json) {
    Write-Output ($report | ConvertTo-Json -Depth 8)
} else {
    $modeTag = 'CHECK'
    if ($DryRun) { $modeTag = 'DRYRUN' } elseif ($Apply) { $modeTag = 'APPLIED' }
    Write-Output (
        'P5_DPI_GUARD [' + $modeTag + '] phys=' + $planTarget.physical_width + 'x' + $planTarget.physical_height +
        ' (' + $planTarget.aspect_class + ' @ ' + $planTarget.dpi_percent + '% DPI) -> render=' +
        $planTarget.render_width + 'x' + $planTarget.render_height +
        ' offset=(' + $planTarget.borderless_offset_x + ',' + $planTarget.borderless_offset_y + ')' +
        ' HIGHDPIAWARE=' + $hasHighDpiFlag +
        ' drift_before=(' + $planBefore.mouse_hotspot_drift_bottom_right_px[0] + ',' + $planBefore.mouse_hotspot_drift_bottom_right_px[1] + ')' +
        ' drift_target=(' + $planTarget.mouse_hotspot_drift_bottom_right_px[0] + ',' + $planTarget.mouse_hotspot_drift_bottom_right_px[1] + ')'
    )
}
