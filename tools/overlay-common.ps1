# 【职责】校验已声明的本地安装路径、校验值及原样恢复的文件和目录。
# 【入口】公开 apply-to-local 与 rollback-local 共用；不包含任何玩家配置。
# 【不变量】不跟随重解析点，不信任外部文件；未知的源文件不能安装。
# 【复核】新建目录、原目录、手改文件、额外文档和旧版备份须分别测试。
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
function Resolve-OverlayRoot([string]$Root) {
    $r = Get-Item -Force -LiteralPath $Root
    if (!$r.PSIsContainer -or ($r.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Expected a real game directory.'
    }
    return [IO.Path]::GetFullPath($r.FullName)
}
function Overlay-RelativeParents([string]$Relative) {
    $separator = $Relative.LastIndexOf('/')
    while ($separator -gt 0) {
        $Relative = $Relative.Substring(0, $separator)
        $Relative
        $separator = $Relative.LastIndexOf('/')
    }
}
function Checked-Child([string]$Root, [string]$Rel) {
    if (!$Rel -or $Rel.Contains('\') -or $Rel.Contains(':') -or $Rel -match '(^|/)(\.{1,2}|)(/|$)' -or `
        [IO.Path]::IsPathRooted($Rel)) {
        throw 'Unsafe relative path in overlay metadata.'
    }
    $p = $Root
    foreach ($part in $Rel.Split('/')) {
        if ($part.IndexOfAny([IO.Path]::GetInvalidFileNameChars()) -ge 0) {
            throw 'Invalid overlay path component.'
        }
        $p = Join-Path $p $part
        $i = Get-Item -LiteralPath $p -Force -ErrorAction SilentlyContinue
        if ($null -ne $i -and ($i.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "Refusing link/reparse path: $Rel"
        }
    }
    return $p
}
function File-Sha([string]$File) {
    if ([IO.File]::Exists($File)) {
        return (Get-FileHash -Algorithm SHA256 -LiteralPath $File).Hash.ToLowerInvariant()
    }
    if ([IO.Directory]::Exists($File)) {
        throw 'A file destination is an existing directory.'
    }
    return $null
}
function New-OverlayToken {
    # The full 128-bit GUID is encoded into 22 filename-safe characters.
    $bytes = [Guid]::NewGuid().ToByteArray()
    $encoded = [Convert]::ToBase64String($bytes)
    return $encoded.TrimEnd([char]'=').Replace('+', '-').Replace('/', '_')
}

function Install-Bytes([string]$Src, [string]$Dst) {
    $dir = [IO.Path]::GetDirectoryName($Dst)
    $null = [IO.Directory]::CreateDirectory($dir)
    $tmp = Join-Path $dir ('.o-' + (New-OverlayToken) + '.tmp')
    try {
        [IO.File]::Copy($Src, $tmp, $false)
        if ([IO.File]::Exists($Dst)) {
            # File.Replace requires a nonempty backup path on some .NET hosts.
            $replaced = $tmp + '.p'
            [IO.File]::Replace($tmp, $Dst, $replaced)
            if ([IO.File]::Exists($replaced)) {
                [IO.File]::Delete($replaced)
            }
        } else {
            [IO.File]::Move($tmp, $Dst)
        }
    } finally {
        if ([IO.File]::Exists($tmp)) {
            [IO.File]::Delete($tmp)
        }
    }
}
function Read-SafeXml([string]$File) {
    $x = New-Object Xml.XmlDocument
    $x.PreserveWhitespace = $true
    $x.XmlResolver = $null
    $settings = New-Object Xml.XmlReaderSettings
    $settings.DtdProcessing = [Xml.DtdProcessing]::Prohibit
    $settings.XmlResolver = $null
    $settings.MaxCharactersInDocument = 33554432
    $reader = [Xml.XmlReader]::Create($File, $settings)
    try {
        $x.Load($reader)
    } finally {
        $reader.Dispose()
    }
    return , $x
}
function Preserve-LocalLogin([string]$Old, [string]$Stage) {
    $oldXml = Read-SafeXml $Old
    $newXml = Read-SafeXml $Stage
    foreach ($xpath in @('/config/publisher_tencent/accountid', '/config/autologin/id', `
        '/config/autologin/password')) {
        $a = $oldXml.SelectNodes($xpath)
        $b = $newXml.SelectNodes($xpath)
        if ($a.Count -gt 1 -or $b.Count -ne 1) {
            throw 'Ambiguous login configuration; not overwriting it.'
        }
        if ($a.Count -eq 1 -and $a[0].HasAttribute('value')) {
            $b[0].SetAttribute('value', $a[0].GetAttribute('value'))
        }
    }
    $newXml.Save($Stage)
}
function Save-Journal([string]$File, $Journal) {
    $data = $Journal | ConvertTo-Json -Depth 5
    $tmp = $File + '.' + (New-OverlayToken)
    [IO.File]::WriteAllText($tmp, $data, (New-Object Text.UTF8Encoding($false)))
    try {
        Install-Bytes $tmp $File
    } finally {
        if ([IO.File]::Exists($tmp)) {
            [IO.File]::Delete($tmp)
        }
    }
}
function Validate-Rel([string]$Rel) {
    if ($Rel -cnotmatch '^(kritika_test|Resource)/.+$') {
        throw 'Overlay mapping is outside its two allowed trees.'
    }
}
function Open-OverlayLock([string]$Game) {
    $parent = Checked-Child $Game 'overlay-backups'
    $null = [IO.Directory]::CreateDirectory($parent)
    $lock = Checked-Child $parent '.overlay.lock'
    return [IO.File]::Open($lock, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
}

function Assert-ClientIdle([string]$Root) {
    if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
        return
    }
    $client = Checked-Child $Root 'kritika_test/JFZR.exe'
    $launcher = Checked-Child $Root 'kritika_test/KritikaLauncher.exe'
    foreach ($p in @(Get-Process -Name 'JFZR', 'KritikaLauncher' -ErrorAction SilentlyContinue)) {
        try {
            if ($p.Path -in @($client, $launcher) -and !$p.HasExited) {
                throw 'Close the local client and launcher before modifying installed sources.'
            }
        } finally {
            $p.Dispose()
        }
    }
}
