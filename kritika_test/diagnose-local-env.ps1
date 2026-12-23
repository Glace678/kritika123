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
function World-Ok($x, [int]$WsPort = 23333) {
    $nodes = $x.SelectNodes('/allm/WorldStatusServerList/item/WorldStatusServiceAddress')
    if (!$nodes.Count) {
        return $false
    }
    foreach ($n in $nodes) {
        $v = $n.GetAttribute('value')
        if (!(Allowed-Target $v) -or $v -notmatch (':' + $WsPort + '$')) {
            return $false
        }
    }
    return $true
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
function Patch-Ok([string]$s) {
    $section = ''
    $world = 0
    foreach ($line in [regex]::Split($s, '\r?\n')) {
        $t = $line.Trim()
        if (!$t -or $t.StartsWith(';') -or $t.StartsWith('#')) {
            continue
        }
        if ($t -match '^\[([^\]]+)\]$') {
            $section = $Matches[1]
            continue
        }
        if ($t -notmatch '^([^=]+)=(.*)$') {
            return $false
        }
        $key = $Matches[1].Trim()
        $v = $Matches[2].Trim()
        if ($section -ieq 'World' -and $key -ieq 'Current') {
            $world++
            if ($v -notmatch '^\d+$') {
                return $false
            }
        }
        if ($key -match 'url|host|address|endpoint|server|(^|_)ip$' -or `
            $v -match '://|^\d{1,3}(\.\d{1,3}){3}(:\d+)?$') {
            if (!(Allowed-Target $v)) {
                return $false
            }
        }
    }
    return $world -eq 1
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
    if (!(Patch-Ok ('[World]' + $nl + 'Current=2')) -or (Patch-Ok ('[World]' + $nl + 'Current=2' + $nl + 'Server=https://outside.example'))) {
        throw 'Patch fixture'
    }
    $flags = Flags-FromLog 'fatal access violation; synthetic login not emitted'
    if ($flags.fatal -ne 1 -or $flags.exception -ne 1) {
        throw 'Log fixture'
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
}
foreach ($name in @('WorldList.xml', 'PatchConfig.ini', 'systemconfig.xml')) {
    try {
        $txt = [IO.File]::ReadAllText((Bounded-Path (Join-Path $dir $name) 4194304))
        switch ($name) {
            'WorldList.xml' {
                $ok = World-Ok (Parse-XmlText $txt) $cfgPorts.worldstatus
            }
            'PatchConfig.ini' {
                $ok = Patch-Ok $txt
            }
            'systemconfig.xml' {
                $ok = System-Ok (Parse-XmlText $txt) $cfgPorts.gateway
            }
        }
        Mark $name (Bool-Status $ok) `
            'Expected local endpoints or numeric patch world selector; values are not echoed.'
    } catch {
        Mark $name 'fail' 'Missing, ambiguous or malformed configuration.'
    }
}
$win = [Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT
try {
    $opt = Option-Values ([IO.File]::ReadAllBytes((Bounded-Path (Join-Path $dir 'option.xml') 33554432)))
    Mark 'option_xml' 'pass' 'UTF-16LE BOM, unique option, resolution and mode.'
    try {
        if (!$win) {
            throw 'No Windows desktop'
        }
        Enable-Native
        $m = [KritikaOfflineDisplay]::Modes()
        Mark 'd3d9_mode' (Display-Result $opt $m) `
            'Default D3D9 adapter: windowed desktop bounds; fullscreen adapter-format modes. Not a render test.'
    } catch {
        Mark 'd3d9_mode' 'unknown' 'No usable D3D9 default adapter.'
    }
} catch {
    Mark 'option_xml' 'fail' 'Unreadable file, BOM, XML structure or display fields.'
}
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
