[CmdletBinding()]
param([string]$GameRoot = '', [switch]$Json, [switch]$SelfTest)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ([string]::IsNullOrWhiteSpace($GameRoot)) {
    $GameRoot = Split-Path -Parent $PSScriptRoot
}
# No write probes, repairs, process launches, DNS or connections to configured addresses.
. (Join-Path $PSScriptRoot "offline-display.ps1")
function Parse-XmlText([string]$Text) {
    $s = New-Object Xml.XmlReaderSettings
    $s.DtdProcessing = [Xml.DtdProcessing]::Prohibit
    $s.XmlResolver = $null
    $s.MaxCharactersInDocument = 33554432
    $sr = New-Object IO.StringReader($Text)
    $r = [Xml.XmlReader]::Create($sr, $s)
    try {
        $x = New-Object Xml.XmlDocument
        $x.XmlResolver = $null
        $x.Load($r)
        return , $x
    }
    finally {
        $r.Dispose()
        $sr.Dispose()
    }
}
function Local-HostName([string]$Value) {
    $n = $Value.Trim().Trim('[', ']')
    if ($n -ieq 'localhost') {
        return $true
    }
    $addr = $null
    if (![Net.IPAddress]::TryParse($n, [ref]$addr)) {
        return $false
    }
    return [Net.IPAddress]::IsLoopback($addr)
}
function Allowed-Target([string]$v) {
    if ([string]::IsNullOrWhiteSpace($v)) {
        return $true
    }
    if ($v -ieq 'WorldList.xml' -or (Local-HostName $v)) {
        return $true
    }
    $u = $null
    $candidate = $v
    if ($candidate -notmatch '^[A-Za-z][A-Za-z0-9+.-]*://') {
        $candidate = 'tcp://' + $candidate
    }
    if (![Uri]::TryCreate($candidate, [UriKind]::Absolute, [ref]$u)) {
        return $false
    }
    return (@('tcp', 'http', 'https') -contains $u.Scheme -and !$u.UserInfo -and (Local-HostName $u.Host))
}
function One-Value($x, [string]$Path) {
    $nodes = $x.SelectNodes($Path)
    if ($nodes.Count -ne 1 -or !$nodes.Item(0).HasAttribute('value')) {
        throw 'Missing or duplicate required XML value.'
    }
    return $nodes.Item(0).GetAttribute('value')
}
function Read-ConfiguredPorts([string]$SerDir) {
    $p = @{
        game = 23331
        gateway = 23332
        worldstatus = 23333
    }
    $cfg = Join-Path $SerDir 'config.properties'
    if ([IO.File]::Exists($cfg)) {
        foreach ($raw in [IO.File]::ReadAllLines($cfg, [Text.Encoding]::UTF8)) {
            if ($raw.Trim() -match '^port\.(game|gateway|worldstatus)\s*=\s*(\d+)$') {
                $p[$Matches[1]] = [int]$Matches[2]
            }
        }
    }
    return $p
}
function Read-Utf16LeText([byte[]]$Bytes) {
    if ($Bytes.Length -lt 4 -or ($Bytes.Length % 2) -ne 0 -or $Bytes[0] -ne 255 -or $Bytes[1] -ne 254) {
        throw 'Invalid or missing UTF-16LE BOM.'
    }
    return (New-Object Text.UnicodeEncoding($false, $true, $true)).GetString($Bytes, 2, $Bytes.Length - 2)
}
function Read-StrictUtf8Text([byte[]]$Bytes) {
    $off = 0
    if ($Bytes.Length -ge 3 -and $Bytes[0] -eq 239 -and $Bytes[1] -eq 187 -and $Bytes[2] -eq 191) {
        $off = 3
    }
    return (New-Object Text.UTF8Encoding($false, $true)).GetString($Bytes, $off, $Bytes.Length - $off)
}
function Test-LoopbackHostPort([string]$Value, [int]$ExpectedPort) {
    if ([string]::IsNullOrWhiteSpace($Value) -or $Value -match '://|[\s/@?#]') { return $false }
    if ($Value -notmatch '^(?:\[([^\]]+)\]|([^:\[\]]+)):(\d+)$') { return $false }
    $hostPart = if ($Matches.ContainsKey(1)) { $Matches[1] } else { $Matches[2] }
    $portVal = 0
    if (![int]::TryParse($Matches[3], [ref]$portVal) -or $portVal -ne $ExpectedPort) { return $false }
    return (Local-HostName $hostPart)
}
function Get-TypedChildValue($Parent, [string]$Tag, [string]$ExpectedType) {
    $nodes = $Parent.SelectNodes($Tag)
    if ($null -eq $nodes -or $nodes.Count -ne 1) { return $null }
    $n = $nodes.Item(0)
    if ($n.GetAttribute('type') -cne $ExpectedType -or !$n.HasAttribute('value')) { return $null }
    return $n.GetAttribute('value')
}
function Inspect-WorldList($x, [int]$WsPort = 23333) {
    $lists = $x.SelectNodes('/allm/WorldStatusServerList')
    if ($null -eq $x.DocumentElement -or $x.DocumentElement.LocalName -cne 'allm' -or `
        $null -eq $lists -or $lists.Count -ne 1 -or $lists.Item(0).GetAttribute('type') -cne 'array') {
        return [pscustomobject]@{ ok = $false; world_numbers = @(); reason = 'Invalid WorldList.xml root or array schema.' }
    }
    $children = $lists.Item(0).SelectNodes('*')
    if ($null -eq $children -or $children.Count -lt 1) {
        return [pscustomobject]@{ ok = $false; world_numbers = @(); reason = 'WorldStatusServerList has no world items.' }
    }
    $nums = New-Object 'Collections.Generic.List[int]'
    foreach ($item in $children) {
        if ($item.LocalName -cne 'item' -or $item.GetAttribute('type') -cne 'WorldStatusServiceInfo') {
            return [pscustomobject]@{ ok = $false; world_numbers = @(); reason = 'Unexpected WorldList.xml item schema.' }
        }
        $numStr = Get-TypedChildValue $item 'WorldNumber' 'int'
        $nameStr = Get-TypedChildValue $item 'WorldName' 'wstring'
        $addrStr = Get-TypedChildValue $item 'WorldStatusServiceAddress' 'wstring'
        if ($null -eq $numStr -or $numStr -notmatch '^\d+$' -or [string]::IsNullOrWhiteSpace($nameStr)) {
            return [pscustomobject]@{ ok = $false; world_numbers = @(); reason = 'Missing or invalid WorldNumber/WorldName schema.' }
        }
        if ($null -eq $addrStr -or !(Test-LoopbackHostPort $addrStr $WsPort)) {
            return [pscustomobject]@{ ok = $false; world_numbers = @(); reason = 'WorldStatusServiceAddress must be loopback host:port without URI scheme.' }
        }
        $nums.Add([int]$numStr)
    }
    return [pscustomobject]@{ ok = $true; world_numbers = $nums.ToArray(); reason = 'Valid WorldList.xml schema and loopback host:port.' }
}
function World-Ok($x, [int]$WsPort = 23333) {
    return (Inspect-WorldList $x $WsPort).ok
}
function System-Ok($x, [int]$GwPort = 23332) {
    foreach ($path in @('/config/gateway/ip', '/config/publisher_tencent/serverip')) {
        if (!(Local-HostName (One-Value $x $path))) {
            return $false
        }
    }
    foreach ($path in @('/config/gateway/port', '/config/publisher_tencent/serverport')) {
        if ((One-Value $x $path) -ne [string]$GwPort) {
            return $false
        }
    }
    if ((One-Value $x '/config/dev/worldlisturl') -ine 'WorldList.xml') {
        return $false
    }
    foreach ($n in $x.SelectNodes('//*[@value]')) {
        if ($n.LocalName -match '(?:url|address|addresses|host|hostname|serverip|endpoint)$') {
            foreach ($v in $n.GetAttribute('value').Split(@(',', ';'), [StringSplitOptions]::RemoveEmptyEntries)) {
                if (!(Allowed-Target $v)) {
                    return $false
                }
            }
        }
    }
    return $true
}
function Inspect-PatchConfig([string]$s) {
    $section = ''
    $worldCount = 0
    $langCount = 0
    $worldId = $null
    foreach ($line in [regex]::Split($s, '\r?\n')) {
        $t = $line.Trim()
        if (!$t -or $t.StartsWith(';') -or $t.StartsWith('#')) { continue }
        if ($t -match '^\[([^\]]+)\]$') {
            $section = $Matches[1].Trim()
            if (@('Language', 'World') -notcontains $section) {
                return [pscustomobject]@{ ok = $false; world_id = $null; reason = 'Non-whitelisted INI section.' }
            }
            continue
        }
        if ($t -notmatch '^([^=]+)=(.*)$') {
            return [pscustomobject]@{ ok = $false; world_id = $null; reason = 'Malformed INI line.' }
        }
        $key = $Matches[1].Trim()
        $v = $Matches[2].Trim()
        if ($section -ieq 'World' -and $key -ieq 'Current') {
            $worldCount++
            if ($v -notmatch '^\d+$') {
                return [pscustomobject]@{ ok = $false; world_id = $null; reason = 'Invalid numeric [World] Current value.' }
            }
            $worldId = [int]$v
            continue
        }
        if ($section -ieq 'Language' -and $key -ieq 'Current') {
            $langCount++
            if ($langCount -gt 1 -or $v -notmatch '^[A-Za-z]{2,8}(?:-[A-Za-z0-9]{2,8})*$') {
                return [pscustomobject]@{ ok = $false; world_id = $null; reason = 'Invalid or duplicate [Language] Current value.' }
            }
            continue
        }
        return [pscustomobject]@{ ok = $false; world_id = $null; reason = 'Non-whitelisted INI key.' }
    }
    if ($worldCount -ne 1) {
        return [pscustomobject]@{ ok = $false; world_id = $null; reason = 'Expected exactly one [World] Current entry.' }
    }
    return [pscustomobject]@{ ok = $true; world_id = $worldId; reason = 'Valid UTF-16LE BOM and whitelisted PatchConfig.ini.' }
}
function Patch-Ok([string]$s) {
    return (Inspect-PatchConfig $s).ok
}
function Flags-FromLog([string]$Tail) {
    $hits = [ordered]@{}
    foreach ($entry in @(@('D3D9', '(?i)D3D(?:9|ERR)|Direct3D'), @('exception', `
        '(?i)exception|access violation'), @('fatal', '(?i)\bfatal\b|\bcrash\b'), @('error', `
            '(?i)\berror\b|\bfailed\b'))) {
        $hits[$entry[0]] = [regex]::Matches($Tail, $entry[1]).Count
    }
    return $hits
}
function Tree-Safe([string]$Path) {
    $base = [IO.Path]::GetFullPath($GameRoot).TrimEnd([IO.Path]::DirectorySeparatorChar)
    $current = [IO.Path]::GetFullPath($Path)
    $prefix = $base + [IO.Path]::DirectorySeparatorChar
    if (!$current.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) {
        return $false
    }
    while ($current -and $current.Length -ge $base.Length) {
        $item = Get-Item -LiteralPath $current -Force -ErrorAction SilentlyContinue
        if ($null -ne $item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            return $false
        }
        if ($current -ieq $base) {
            return $true
        }
        $current = [IO.Path]::GetDirectoryName($current)
    }
    return $false
}
function Bounded-Path([string]$p, [int]$Limit) {
    if (!(Tree-Safe $p)) {
        throw 'Refusing linked input.'
    }
    $f = Get-Item -Force -LiteralPath $p -ErrorAction Stop
    if ($f.PSIsContainer -or $f.Length -gt $Limit -or ($f.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Refused unbounded/link input.'
    }
    return $f.FullName
}
function Last-Flags([string]$Path) {
    $f = [IO.File]::Open($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
    try {
        $head = New-Object byte[] 2
        $count = $f.Read($head, 0, 2)
        $len = [int][Math]::Min($f.Length, 65536)
        $null = $f.Seek(-$len, [IO.SeekOrigin]::End)
        $b = New-Object byte[] $len
        $got = 0
        while ($got -lt $len) {
            $read = $f.Read($b, $got, $len - $got)
            if (!$read) {
                break
            }
            $got += $read
        }
        $enc = [Text.Encoding]::UTF8
        if ($count -eq 2 -and $head[0] -eq 255 -and $head[1] -eq 254) {
            $enc = [Text.Encoding]::Unicode
        }
        return Flags-FromLog ($enc.GetString($b, 0, $got))
    } finally {
        $f.Dispose()
    }
}
function Mark([string]$Name, [string]$Status, [string]$Detail) {
    $items.Add([pscustomobject]@{
        check = $Name
        status = $Status
        detail = $Detail
    })
}
function Bool-Status([bool]$b) {
    if ($b) {
        return 'pass'
    }
    return 'fail'
}
function Invoke-ExternalWithTimeout([string]$FileName, [string]$Arguments, [int]$TimeoutMs = 3000) {
    $psi = New-Object Diagnostics.ProcessStartInfo
    $psi.FileName = $FileName
    $psi.Arguments = $Arguments
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.CreateNoWindow = $true
    $proc = New-Object Diagnostics.Process
    $proc.StartInfo = $psi
    try {
        $null = $proc.Start()
        $outTask = $proc.StandardOutput.ReadToEndAsync()
        $errTask = $proc.StandardError.ReadToEndAsync()
        if (!$proc.WaitForExit($TimeoutMs)) {
            try { $proc.Kill() } catch { $null = $_ }
            return [pscustomobject]@{ timedOut = $true; exitCode = -1; stdout = ''; stderr = 'Timed out.' }
        }
        $stdout = if ($outTask.Wait(500)) { $outTask.Result } else { '' }
        $stderr = if ($errTask.Wait(500)) { $errTask.Result } else { '' }
        return [pscustomobject]@{ timedOut = $false; exitCode = $proc.ExitCode; stdout = $stdout; stderr = $stderr }
    } catch {
        return [pscustomobject]@{ timedOut = $false; exitCode = -1; stdout = ''; stderr = $_.Exception.Message }
    } finally {
        $proc.Dispose()
    }
}
function Parse-NetstatListeners([string]$Output, [int]$Port) {
    $pids = New-Object 'Collections.Generic.HashSet[int]'
    foreach ($line in [regex]::Split($Output, '\r?\n')) {
        if ($line -match '^\s*TCP\s+\S+:(\d+)\s+\S+\s+LISTENING\s+(\d+)\s*$') {
            if ([int]$Matches[1] -eq $Port -and [int]$Matches[2] -gt 0) {
                $null = $pids.Add([int]$Matches[2])
            }
        }
    }
    return @($pids)
}
function Parse-SsListeners([string]$Output) {
    $rows = New-Object 'Collections.Generic.List[object]'
    $seen = New-Object 'Collections.Generic.HashSet[int]'
    foreach ($m in [regex]::Matches($Output, '\("([^"]+)",pid=(\d+)')) {
        $ownerPid = [int]$m.Groups[2].Value
        if ($ownerPid -gt 0 -and $seen.Add($ownerPid)) {
            $rows.Add([pscustomobject]@{ pid = $ownerPid; name = $m.Groups[1].Value })
        }
    }
    return @($rows.ToArray())
}
function Get-ProcNameByPid([int]$OwnerPid) {
    try {
        $p = Get-Process -Id $OwnerPid -ErrorAction Stop
        if ($null -ne $p -and ![string]::IsNullOrWhiteSpace($p.ProcessName)) {
            return $p.ProcessName
        }
    } catch {
        $null = $_
    }
    return 'unknown'
}
function Get-PortListeners([int]$Port, [bool]$IsWin) {
    if ($IsWin) {
        $pids = @()
        if ($null -ne (Get-Command 'Get-NetTCPConnection' -ErrorAction SilentlyContinue)) {
            try {
                $conns = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
                $pids = @($conns | Where-Object { $_.OwningProcess -gt 0 } | ForEach-Object { [int]$_.OwningProcess } | Select-Object -Unique)
            } catch {
                $pids = @()
            }
        }
        if ($pids.Count -eq 0) {
            $res = Invoke-ExternalWithTimeout 'netstat.exe' '-ano -p TCP' 3000
            if (!$res.timedOut -and $res.exitCode -eq 0) {
                $pids = @(Parse-NetstatListeners $res.stdout $Port)
            }
        }
        return @($pids | ForEach-Object { [pscustomobject]@{ pid = $_; name = (Get-ProcNameByPid $_) } })
    }
    $ssRes = Invoke-ExternalWithTimeout 'ss' ('-H -ltnp "sport = :' + $Port + '"') 3000
    if (!$ssRes.timedOut -and $ssRes.exitCode -eq 0) {
        return @(Parse-SsListeners $ssRes.stdout)
    }
    return @()
}
function Classify-PortOwner([int]$Port, [bool]$Connected, [object[]]$Listeners) {
    if ($Listeners.Count -eq 0) {
        if ($Connected) {
            return [pscustomobject]@{ status = 'unknown'; detail = ('Port {0} is open, but owning process could not be determined.' -f $Port) }
        }
        return [pscustomobject]@{ status = 'warn'; detail = ('No listening process on port {0} (server not started).' -f $Port) }
    }
    $summary = @($Listeners | ForEach-Object { ('pid={0}, process={1}' -f $_.pid, $_.name) }) -join '; '
    $thirdParty = @($Listeners | Where-Object { $_.name -notmatch '^(java|javaw)(\.exe)?$' })
    if ($thirdParty.Count -gt 0) {
        return [pscustomobject]@{ status = 'fail'; detail = ('Port {0} occupied by third-party process: {1}.' -f $Port, $summary) }
    }
    return [pscustomobject]@{ status = 'pass'; detail = ('Legitimate local server listening on port {0}: {1}.' -f $Port, $summary) }
}
function Test-VcppRuntime([bool]$IsWin) {
    if (!$IsWin) {
        return [pscustomobject]@{ status = 'unknown'; detail = 'Non-Windows environment; VC++ runtime check unavailable.' }
    }
    $winRoot = [Environment]::GetFolderPath([Environment+SpecialFolder]::Windows)
    if ([string]::IsNullOrWhiteSpace($winRoot)) { $winRoot = $env:SystemRoot }
    $dirs = @(Join-Path $winRoot 'System32')
    $wow = Join-Path $winRoot 'SysWOW64'
    if ([IO.Directory]::Exists($wow)) { $dirs += $wow }
    $dlls = @('vcruntime140.dll', 'msvcp140.dll')
    $missing = New-Object 'Collections.Generic.List[string]'
    $foundCount = 0
    foreach ($d in $dirs) {
        $tag = Split-Path -Leaf $d
        foreach ($dll in $dlls) {
            if ([IO.File]::Exists((Join-Path $d $dll))) { $foundCount++ } else { $missing.Add($tag + '\' + $dll) }
        }
    }
    $regHits = New-Object 'Collections.Generic.List[string]'
    foreach ($rk in @(
        'HKLM:\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x86',
        'HKLM:\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64',
        'HKLM:\SOFTWARE\WOW6432Node\Microsoft\VisualStudio\14.0\VC\Runtimes\x86',
        'HKLM:\SOFTWARE\WOW6432Node\Microsoft\VisualStudio\14.0\VC\Runtimes\x64'
    )) {
        try {
            $props = Get-ItemProperty -LiteralPath $rk -ErrorAction Stop
            if ($null -ne $props -and $props.PSObject.Properties['Installed'] -and [int]$props.Installed -eq 1) {
                $regHits.Add((Split-Path -Leaf $rk))
            }
        } catch { $null = $_ }
    }
    if ($regHits.Count -eq 0) {
        foreach ($uk in @('HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*', 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*')) {
            try {
                $un = @(Get-ItemProperty -Path $uk -ErrorAction SilentlyContinue | Where-Object {
                    $_.PSObject.Properties['DisplayName'] -and $_.DisplayName -like '*Visual C++*Redistributable*'
                })
                if ($un.Count -gt 0) { $regHits.Add('Uninstall(' + $un.Count + ')'); break }
            } catch { $null = $_ }
        }
    }
    if ($foundCount -eq 0) {
        return [pscustomobject]@{ status = 'fail'; detail = ('Missing VC++ runtime DLLs ({0}). Install Microsoft Visual C++ 2015-2022 Redistributable (x86/x64).' -f ($missing -join ', ')) }
    }
    if ($missing.Count -gt 0 -or $regHits.Count -eq 0) {
        $regText = if ($regHits.Count -gt 0) { ($regHits -join ',') } else { 'none' }
        return [pscustomobject]@{ status = 'warn'; detail = ('Partial VC++ runtime: missing=[{0}], registry={1}.' -f ($missing -join ', '), $regText) }
    }
    return [pscustomobject]@{ status = 'pass'; detail = ('VC++ runtime DLLs present in {0}; registry={1}.' -f ((@($dirs | ForEach-Object { Split-Path -Leaf $_ })) -join '/'), ($regHits -join ',')) }
}
function Test-DirectX9Runtime([bool]$IsWin) {
    if (!$IsWin) {
        return [pscustomobject]@{ status = 'unknown'; detail = 'Non-Windows environment; DirectX 9 runtime check unavailable.' }
    }
    $winRoot = [Environment]::GetFolderPath([Environment+SpecialFolder]::Windows)
    if ([string]::IsNullOrWhiteSpace($winRoot)) { $winRoot = $env:SystemRoot }
    $dirs = @(Join-Path $winRoot 'System32')
    $wow = Join-Path $winRoot 'SysWOW64'
    if ([IO.Directory]::Exists($wow)) { $dirs += $wow }
    $hasD3d9 = $false
    $hasD3dx943 = $false
    $hasAnyD3dx9 = $false
    $hasXinput = $false
    foreach ($d in $dirs) {
        if ([IO.File]::Exists((Join-Path $d 'd3d9.dll'))) { $hasD3d9 = $true }
        if ([IO.File]::Exists((Join-Path $d 'd3dx9_43.dll'))) { $hasD3dx943 = $true; $hasAnyD3dx9 = $true }
        if (!$hasAnyD3dx9) {
            try {
                if (@([IO.Directory]::GetFiles($d, 'd3dx9_*.dll')).Count -gt 0) { $hasAnyD3dx9 = $true }
            } catch { $null = $_ }
        }
        if ([IO.File]::Exists((Join-Path $d 'xinput1_3.dll'))) { $hasXinput = $true }
    }
    $missing = New-Object 'Collections.Generic.List[string]'
    if (!$hasD3d9) { $missing.Add('d3d9.dll') }
    if (!$hasAnyD3dx9) { $missing.Add('d3dx9_43.dll') }
    if (!$hasXinput) { $missing.Add('xinput1_3.dll') }
    if ($missing.Count -gt 0) {
        return [pscustomobject]@{ status = 'fail'; detail = ('Missing DirectX 9 components: {0}. Install DirectX End-User Runtimes (June 2010).' -f ($missing -join ', ')) }
    }
    if (!$hasD3dx943) {
        return [pscustomobject]@{ status = 'warn'; detail = 'd3d9.dll and xinput1_3.dll present; d3dx9_43.dll absent (other d3dx9_*.dll found).' }
    }
    return [pscustomobject]@{ status = 'pass'; detail = 'DirectX 9 components present: d3d9.dll, d3dx9_43.dll, xinput1_3.dll.' }
}
function Test-D3D9Mode($Opt, [bool]$IsWin) {
    if (!$IsWin) {
        $note = if ($null -eq $Opt) { ' (option.xml unavailable)' } else { '' }
        return [pscustomobject]@{ status = 'unknown'; detail = ('Non-Windows environment; D3D9 adapter check unavailable{0}.' -f $note) }
    }
    try {
        Enable-Native
        $m = @([KritikaOfflineDisplay]::Modes())
        if ($null -ne $Opt) {
            return [pscustomobject]@{
                status = (Display-Result $Opt $m)
                detail = 'Default D3D9 adapter: windowed desktop bounds; fullscreen adapter-format modes. Not a render test.'
            }
        }
        if ($m.Count -gt 0) {
            return [pscustomobject]@{
                status = 'warn'
                detail = ('Default D3D9 adapter enumerated (desktop={0}, modes={1}), but option.xml unavailable for mode match.' -f $m[0], [Math]::Max(0, $m.Count - 1))
            }
        }
        return [pscustomobject]@{ status = 'unknown'; detail = 'D3D9 adapter returned no modes; option.xml unavailable.' }
    } catch {
        $note = if ($null -eq $Opt) { ' (option.xml unavailable)' } else { '' }
        return [pscustomobject]@{ status = 'unknown'; detail = ('No usable D3D9 default adapter{0}.' -f $note) }
    }
}
function Test-FileReadOnlyLocks([string]$Dir) {
    $targets = @('PatchConfig.ini', 'WorldList.xml', 'systemconfig.xml', 'option.xml')
    $issues = New-Object 'Collections.Generic.List[string]'
    $checked = 0
    foreach ($name in $targets) {
        $full = Join-Path $Dir $name
        if (!(Tree-Safe $full) -or ![IO.File]::Exists($full)) {
            continue
        }
        $checked++
        $reasons = New-Object 'Collections.Generic.List[string]'
        try {
            $attrs = [IO.File]::GetAttributes($full)
            if (($attrs -band [IO.FileAttributes]::ReadOnly) -ne 0) {
                $reasons.Add('readonly')
            }
        } catch {
            $reasons.Add('attr_unreadable')
        }
        $access = if ($reasons.Contains('readonly')) { [IO.FileAccess]::Read } else { [IO.FileAccess]::ReadWrite }
        $fs = $null
        try {
            $fs = [IO.File]::Open($full, [IO.FileMode]::Open, $access, [IO.FileShare]::ReadWrite)
        } catch [UnauthorizedAccessException] {
            if (!$reasons.Contains('readonly')) { $reasons.Add('no_write_access') }
        } catch [IO.IOException] {
            $reasons.Add('locked')
        } catch {
            $reasons.Add('open_failed')
        } finally {
            if ($null -ne $fs) { $fs.Dispose() }
        }
        if ($reasons.Count -gt 0) {
            $issues.Add(('{0} ({1})' -f $name, ($reasons -join '+')))
        }
    }
    if ($issues.Count -gt 0) {
        return [pscustomobject]@{ status = 'fail'; detail = ('Blocked config files: {0}. Clear ReadOnly attribute or close locking process.' -f ($issues -join ', ')) }
    }
    if ($checked -eq 0) {
        return [pscustomobject]@{ status = 'warn'; detail = 'No target config files found in kritika_test/ to check for ReadOnly or locks.' }
    }
    return [pscustomobject]@{ status = 'pass'; detail = ('Checked {0}/{1} config files; none are ReadOnly or exclusively locked.' -f $checked, $targets.Count) }
}
function Parse-W32tmStatus([string]$Output) {
    $source = 'unknown'
    if ($Output -match '(?im)(?:Source|源)\s*:\s*([^\r\n]+)') {
        $source = $Matches[1].Trim()
    }
    if ($Output -match '(?im)(?:Phase Offset|相位偏移)\s*:\s*([+-]?\d+(?:\.\d+)?)\s*s') {
        $offset = 0.0
        if ([double]::TryParse($Matches[1], [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$offset)) {
            $abs = [Math]::Abs($offset)
            if ($abs -le 5.0) {
                return [pscustomobject]@{ status = 'pass'; detail = ('Clock synchronized; phase_offset={0:F3}s, source={1}.' -f $offset, $source) }
            }
            if ($abs -le 60.0) {
                return [pscustomobject]@{ status = 'warn'; detail = ('Clock drift detected; phase_offset={0:F3}s (>5s), source={1}.' -f $offset, $source) }
            }
            return [pscustomobject]@{ status = 'fail'; detail = ('Severe clock drift; phase_offset={0:F3}s (>60s), source={1}. Sync Windows Time.' -f $offset, $source) }
        }
    }
    if ($source -match '(?i)Local CMOS|Free-running') {
        return [pscustomobject]@{ status = 'warn'; detail = ('Windows Time is unsynchronized (source={0}).' -f $source) }
    }
    return [pscustomobject]@{ status = 'unknown'; detail = ('Unable to parse w32tm phase offset (source={0}).' -f $source) }
}
function Test-ClockDrift([bool]$IsWin) {
    if (!$IsWin) {
        return [pscustomobject]@{ status = 'unknown'; detail = 'Non-Windows environment; w32tm clock drift check unavailable.' }
    }
    $res = Invoke-ExternalWithTimeout 'w32tm.exe' '/query /status' 3000
    if (!$res.timedOut -and $res.exitCode -eq 0 -and ![string]::IsNullOrWhiteSpace($res.stdout)) {
        return Parse-W32tmStatus $res.stdout
    }
    $svcState = 'unavailable'
    try {
        $svc = Get-Service -Name 'W32Time' -ErrorAction Stop
        if ($null -ne $svc) { $svcState = [string]$svc.Status }
    } catch { $null = $_ }
    $reason = if ($res.timedOut) { 'timed out' } else { ('exit=' + $res.exitCode) }
    return [pscustomobject]@{ status = 'unknown'; detail = ('w32tm /query /status unavailable ({0}); W32Time service={1}.' -f $reason, $svcState) }
}
if ($SelfTest) {
    Enable-Native # compile only; synthetic tests do not call native DLLs or connect.
    $xml = '<allm><Option><Resolution value="(1280, 720 )"/><ScreenMode value="0"/></Option></allm>'
    $enc = [Text.Encoding]::Unicode
    $opt = Option-Values ([byte[]]($enc.GetPreamble() + $enc.GetBytes($xml)))
    if ((Display-Result $opt @('1920x1080', '1920x1080')) -ne 'pass') {
        throw 'Windowed fixture'
    }
    $opt.mode = '1'
    if ((Display-Result $opt @('1920x1080', '1920x1080')) -ne 'fail') {
        throw 'Fullscreen fixture'
    }
    $opt.width = 1920
    $opt.height = 1080
    if ((Display-Result $opt @('1920x1080', '1920x1080')) -ne 'pass') {
        throw 'Mode list fixture'
    }
    $opt.mode = '0'
    $opt.width = 2200
    if ((Display-Result $opt @('1920x1080')) -ne 'fail') {
        throw 'Oversize fixture'
    }
    $bad = $false
    try {
        $null = Option-Values ([byte[]](0, 1, 2))
    } catch {
        $bad = $true
    }
    if (!$bad) {
        throw 'Missing BOM accepted'
    }
    $bad = $false
    try {
        $null = Parse-XmlText '<!DOCTYPE a [<!ENTITY b "c">]><a>&b;</a>'
    } catch {
        $bad = $true
    }
    if (!$bad) {
        throw 'DTD accepted'
    }
    if (!(Allowed-Target '[::1]:3333') -or (Allowed-Target 'https://outside.example') -or (Allowed-Target '127.0.0.1.evil.example')) {
        throw 'Loopback fixture'
    }
    $nl = [Environment]::NewLine
    if (!(Patch-Ok ('[Language]' + $nl + 'Current=en-en' + $nl + '[World]' + $nl + 'Current=1')) -or `
        (Patch-Ok ('[World]' + $nl + 'Current=1' + $nl + 'CustomMirror=127.0.0.1')) -or `
        (Patch-Ok ('[Patch]' + $nl + 'Current=1'))) {
        throw 'Patch fixture'
    }
    $goodWorld = Parse-XmlText '<allm><WorldStatusServerList type="array"><item type="WorldStatusServiceInfo"><WorldNumber type="int" value="1"/><WorldName type="wstring" value="Local"/><WorldStatusServiceAddress type="wstring" value="127.0.0.1:23333"/></item></WorldStatusServerList></allm>'
    $httpWorld = Parse-XmlText '<allm><WorldStatusServerList type="array"><item type="WorldStatusServiceInfo"><WorldNumber type="int" value="1"/><WorldName type="wstring" value="Local"/><WorldStatusServiceAddress type="wstring" value="http://127.0.0.1:23333"/></item></WorldStatusServerList></allm>'
    if (!(World-Ok $goodWorld 23333) -or (World-Ok $httpWorld 23333)) {
        throw 'World fixture'
    }
    $badUtf8 = $false
    try { $null = Read-StrictUtf8Text ([byte[]](0xFF, 0xFE, 0x3C)) } catch { $badUtf8 = $true }
    if (!$badUtf8) { throw 'Invalid UTF-8 accepted' }
    $flags = Flags-FromLog 'fatal access violation; synthetic login not emitted'
    if ($flags.fatal -ne 1 -or $flags.exception -ne 1) {
        throw 'Log fixture'
    }
    $nsPids = @(Parse-NetstatListeners ('  TCP    127.0.0.1:23333        0.0.0.0:0              LISTENING       4242' + $nl) 23333)
    if ($nsPids.Count -ne 1 -or $nsPids[0] -ne 4242) {
        throw 'Netstat parser fixture'
    }
    $poIdle = Classify-PortOwner 23333 $false @()
    $poJava = Classify-PortOwner 23333 $true @([pscustomobject]@{ pid = 100; name = 'java' })
    $poThird = Classify-PortOwner 23333 $true @([pscustomobject]@{ pid = 200; name = 'python3' })
    if ($poIdle.status -ne 'warn' -or $poJava.status -ne 'pass' -or $poThird.status -ne 'fail') {
        throw 'Port owner classifier fixture'
    }
    $clkOk = Parse-W32tmStatus ('Source: time.windows.com' + $nl + 'Phase Offset: +0.0123456s')
    $clkDrift = Parse-W32tmStatus ('Source: time.windows.com' + $nl + 'Phase Offset: -120.500s')
    if ($clkOk.status -ne 'pass' -or $clkDrift.status -ne 'fail') {
        throw 'Clock drift parser fixture'
    }
    $out = [pscustomobject]@{
        self_test = $true
        ok = $true
    }
    if ($Json) {
        $out | ConvertTo-Json -Compress
    } else {
        $out
    }
    return
}
$items = New-Object 'Collections.Generic.List[object]'
$dir = Join-Path ([IO.Path]::GetFullPath($GameRoot)) 'kritika_test'
$ser = Join-Path $dir 'ser'
$win = [Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT
$cfgPorts = Read-ConfiguredPorts $ser
foreach ($port in @($cfgPorts.game, $cfgPorts.gateway, $cfgPorts.worldstatus)) {
    $c = New-Object Net.Sockets.TcpClient
    try {
        $t = $c.ConnectAsync('127.0.0.1', $port)
        $ok = $t.Wait(350) -and $c.Connected
    } catch {
        $ok = $false
    } finally {
        $c.Dispose()
    }
    Mark ('loopback_' + $port) (Bool-Status $ok) 'Only the literal IPv4 loopback was probed.'
    $listeners = @(Get-PortListeners $port $win)
    $ownerRes = Classify-PortOwner $port $ok $listeners
    Mark ('port_owner_' + $port) $ownerRes.status $ownerRes.detail
}
$worldInfo = $null
$patchInfo = $null
foreach ($name in @('WorldList.xml', 'PatchConfig.ini', 'systemconfig.xml')) {
    try {
        $rawBytes = [IO.File]::ReadAllBytes((Bounded-Path (Join-Path $dir $name) 4194304))
        switch ($name) {
            'WorldList.xml' {
                $worldInfo = Inspect-WorldList (Parse-XmlText (Read-StrictUtf8Text $rawBytes)) $cfgPorts.worldstatus
                Mark $name (Bool-Status $worldInfo.ok) $worldInfo.reason
            }
            'PatchConfig.ini' {
                $patchInfo = Inspect-PatchConfig (Read-Utf16LeText $rawBytes)
                Mark $name (Bool-Status $patchInfo.ok) $patchInfo.reason
            }
            'systemconfig.xml' {
                $ok = System-Ok (Parse-XmlText (Read-StrictUtf8Text $rawBytes)) $cfgPorts.gateway
                Mark $name (Bool-Status $ok) 'Strict UTF-8 and local gateway/endpoint check; values are not echoed.'
            }
        }
    } catch {
        Mark $name 'fail' 'Missing, invalid encoding/BOM, or malformed configuration.'
    }
}
if ($null -ne $worldInfo -and $worldInfo.ok -and $null -ne $patchInfo -and $patchInfo.ok -and `
    ($worldInfo.world_numbers -contains $patchInfo.world_id)) {
    Mark 'world_id_consistency' 'pass' 'PatchConfig.ini [World] Current matches a WorldList.xml WorldNumber.'
} else {
    Mark 'world_id_consistency' 'fail' 'PatchConfig.ini [World] Current does not match WorldList.xml WorldNumber.'
}
$opt = $null
try {
    $opt = Option-Values ([IO.File]::ReadAllBytes((Bounded-Path (Join-Path $dir 'option.xml') 33554432)))
    Mark 'option_xml' 'pass' 'UTF-16LE BOM, unique option, resolution and mode.'
} catch {
    Mark 'option_xml' 'fail' 'Unreadable file, BOM, XML structure or display fields.'
}
$d3dModeRes = Test-D3D9Mode $opt $win
Mark 'd3d9_mode' $d3dModeRes.status $d3dModeRes.detail
$vcppRes = Test-VcppRuntime $win
Mark 'vcpp_runtime' $vcppRes.status $vcppRes.detail
$dx9Res = Test-DirectX9Runtime $win
Mark 'directx9_runtime' $dx9Res.status $dx9Res.detail
$roRes = Test-FileReadOnlyLocks $dir
Mark 'file_readonly_locks' $roRes.status $roRes.detail
$clkRes = Test-ClockDrift $win
Mark 'clock_drift' $clkRes.status $clkRes.detail
foreach ($spec in @(@('portable_java', 'runtime/bin/java.exe'), @('server_jar', 'app/server.jar'), `
    @('database', 'data/jfzr.db'))) {
    Mark $spec[0] (Bool-Status ((Tree-Safe (Join-Path $ser $spec[1])) -and [IO.File]::Exists((Join-Path $ser `
        $spec[1])))) 'Existence only; no binaries opened or started.'
}
$logdir = Join-Path $ser 'server-source/logs'
if (!(Tree-Safe $logdir) -or ![IO.Directory]::Exists($logdir)) {
    Mark 'log_directory_access' 'fail' 'Server log directory does not exist.'
}
elseif (!$win) {
    Mark 'log_directory_access' 'unknown' 'Windows access check unavailable.'
}
else {
    try {
        Enable-Native
        $access = [KritikaOfflineDisplay]::DirectoryCreateAccess($logdir)
        Mark 'log_directory_access' (Bool-Status ($access -eq 0)) `
            'Directory FILE_ADD_FILE access without writing a probe.'
    }
    catch {
        Mark 'log_directory_access' 'unknown' 'Windows access could not be determined.'
    }
}
$logs = @(foreach ($where in @($dir, (Join-Path $dir 'log'), (Join-Path $dir 'logs'))) {
    if ((Tree-Safe $where) -and [IO.Directory]::Exists($where)) {
        Get-ChildItem -LiteralPath $where -Filter '*.log' -File | Where-Object {
            !($_.Attributes -band [IO.FileAttributes]::ReparsePoint)
        }
    }
})
$latest = $logs | Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
if ($null -eq $latest) {
    Mark 'client_log' 'unknown' 'No local client log found.'
}
else {
    try {
        $c = Last-Flags $latest.FullName
        Mark 'client_log' 'info' `
            ('Tail <=64 KiB; D3D9={0}, exceptions={1}, fatal={2}, errors={3}. No raw log content.' -f $c.D3D9, `
                $c.exception, $c.fatal, $c.error)
    }
    catch {
        Mark 'client_log' 'unknown' 'Log unavailable; no raw content was included.'
    }
}
$fail = @($items | Where-Object {
    $_.status -eq 'fail'
}).Count
$out = [pscustomobject]@{
    ok = ($fail -eq 0)
    failed = $fail
    checks = $items.ToArray()
}
if ($Json) {
    $out | ConvertTo-Json -Depth 4 -Compress
} else {
    $out
}
if ($fail) {
    exit 2
}
