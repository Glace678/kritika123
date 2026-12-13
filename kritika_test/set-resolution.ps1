[CmdletBinding()]
param(
[string]$Option = '',
[string]$Fallback,
[ValidateRange(0, 16384)][int]$Width = 0,
[ValidateRange(0, 16384)][int]$Height = 0,
[switch]$DryRun
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ([string]::IsNullOrWhiteSpace($Option)) {
    $Option = Join-Path $PSScriptRoot 'option.xml'
}
$Option = [IO.Path]::GetFullPath($Option)
$useDefaultFallbacks = !$Fallback
if ($useDefaultFallbacks) {
    $Fallback = Join-Path ([IO.Path]::GetDirectoryName($Option)) 'option.sm1.bak'
}
function Read-Options([string] $File) {
    $x = New-Object System.Xml.XmlDocument
    $x.PreserveWhitespace = $true
    $x.XmlResolver = $null
    $s = New-Object System.Xml.XmlReaderSettings
    $s.DtdProcessing = [Xml.DtdProcessing]::Prohibit
    $s.XmlResolver = $null
    $s.MaxCharactersInDocument = 33554432
    $r = [Xml.XmlReader]::Create($File, $s)
    try {
        $x.Load($r)
    } finally {
        $r.Dispose()
    }
    $opts = $x.SelectNodes('/allm/Option')
    if ($opts.Count -ne 1) {
        throw 'Expected one /allm/Option element.'
    }
    return , $x
}
if (($Width -eq 0) -ne ($Height -eq 0)) {
    throw 'Supply Width and Height together.'
}
if (!$Width) {
    Add-Type -AssemblyName System.Windows.Forms
    $wa = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
    $Width = [Math]::Max(320, $wa.Width - 16)
    $Height = [Math]::Max(200, $wa.Height - 40)
}
if ($Width -lt 320 -or $Height -lt 200) {
    throw 'Invalid window dimensions.'
}
function Read-FirstFallbackOption($candidates) {
    $doc = $null
    foreach ($candidate in $candidates) {
        if (!(Test-Path -LiteralPath $candidate -PathType Leaf)) {
            continue
        }
        try {
            $doc = Read-Options $candidate
            break
        } catch {
            continue
        }
    }
    return , $doc
}

$needsRecovery = $false
try {
    $doc = Read-Options $Option
} catch {
    $failure = $_.Exception.Message
    $candidates = @($Fallback)
    if ($useDefaultFallbacks) {
        $candidates += ($Option + '.before-repair.bak')
    }
    $doc = Read-FirstFallbackOption $candidates
    if ($null -eq $doc) {
        throw ('Cannot safely repair option.xml without a readable local fallback: ' + $failure)
    }
    $needsRecovery = $true
}
$parent = $doc.SelectSingleNode('/allm/Option')
$changed = $needsRecovery
foreach ($spec in @(@('Resolution', 'int2', "($Width, $Height )"), @('ScreenMode', 'uint32', '0'))) {
    $nodes = $parent.SelectNodes($spec[0])
    if ($nodes.Count -gt 1) {
        throw ('Ambiguous duplicate option: ' + $spec[0])
    }
    if (!$nodes.Count) {
        $node = $doc.CreateElement($spec[0])
        $null = $parent.AppendChild($node)
        $changed = $true
    } else {
        $node = $nodes.Item(0)
    }
    if ($node.GetAttribute('type') -cne $spec[1] -or $node.GetAttribute('value') -cne $spec[2]) {
        $node.SetAttribute('type', $spec[1])
        $node.SetAttribute('value', $spec[2])
        $changed = $true
    }
}
if (!$changed) {
    Write-Output "OPTION_OK ${Width}x${Height} windowed"
    return
}
if ($DryRun) {
    Write-Output "WOULD_REPAIR ${Width}x${Height} windowed"
    return
}
$targetDir = [IO.Path]::GetDirectoryName($Option)
$temp = Join-Path $targetDir ('.option-' + [Guid]::NewGuid().ToString('N') + '.tmp')
try {
    $settings = New-Object Xml.XmlWriterSettings
    # The native client writes UTF-16LE with a BOM. Preserve its convention and all unrelated nodes.
    $settings.Encoding = New-Object Text.UnicodeEncoding($false, $true)
    $settings.Indent = $false
    $settings.NewLineHandling = [Xml.NewLineHandling]::None
    $settings.OmitXmlDeclaration = !($doc.FirstChild -is [Xml.XmlDeclaration])
    $out = [Xml.XmlWriter]::Create($temp, $settings)
    try {
        $doc.Save($out)
    } finally {
        $out.Dispose()
    }
    $checked = Read-Options $temp
    if ($checked.SelectSingleNode('/allm/Option/Resolution').GetAttribute('value') -cne "($Width, $Height )" -or
    $checked.SelectSingleNode('/allm/Option/ScreenMode').GetAttribute('value') -cne '0') {
        throw 'Verification failed; original is untouched.'
    }
    if ([IO.File]::Exists($Option)) {
        $backup = $Option + '.before-repair.bak'
        if ($needsRecovery) {
            $backup = $Option + '.before-recovery-' + [Guid]::NewGuid().ToString('N') + '.bak'
        }
        [IO.File]::Replace($temp, $Option, $backup)
    } else {
        [IO.File]::Move($temp, $Option)
    }
} finally {
    if ([IO.File]::Exists($temp)) {
        [IO.File]::Delete($temp)
    }
}
Write-Output "OPTION_REPAIRED ${Width}x${Height} windowed"
