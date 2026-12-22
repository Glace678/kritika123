# 【模块职责】在移动 Windows 云电脑上一键部署并启动 MCP 服务与公网 HTTPS 内网穿透。
# 【上游入口与下游输出】准备 Python 与 cloudflared（失败自动切内置 SSH 穿透），输出公网 URL 与 Token。
# 【线程模型与不变量】MCP 仅监听 127.0.0.1，公网入口必须带 Bearer Token；退出自动清理子进程。
# 【安全修改指南（供人类与轻量 AI 阅读）】国内移动网络优先走 HTTP/2 穿透；绝不关闭 Token 鉴权。
[CmdletBinding()]
param(
    [int]$Port = 8765,
    [string]$Root = "C:\KritikaMCP",
    [ValidateSet("auto", "cloudflared", "ssh", "pinggy")]
    [string]$Tunnel = "auto"
)

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
New-Item -ItemType Directory -Force -Path $Root | Out-Null

function Get-FileWithMirrors([string[]]$Urls, [string]$OutFile) {
    foreach ($u in $Urls) {
        try {
            Write-Host "[Download] $u" -ForegroundColor Cyan
            Invoke-WebRequest -Uri $u -OutFile $OutFile -UseBasicParsing -TimeoutSec 35
            if ((Test-Path $OutFile) -and (Get-Item $OutFile).Length -gt 1024) { return $true }
        } catch {
            Write-Host "  fallback: $($_.Exception.Message)" -ForegroundColor DarkGray
        }
    }
    return $false
}

# 1. Ensure Python 3
$pyCmd = Get-Command python, python3 -ErrorAction SilentlyContinue | Where-Object { $_.Source -notlike "*WindowsApps*" } | Select-Object -First 1
if (-not $pyCmd) {
    $embedZip = Join-Path $Root "python-embed.zip"
    $embedDir = Join-Path $Root "python-embed"
    if (-not (Test-Path "$embedDir\python.exe")) {
        $ok = Get-FileWithMirrors @(
            "https://mirrors.huaweicloud.com/python/3.11.9/python-3.11.9-embed-amd64.zip",
            "https://registry.npmmirror.com/-/binary/python/3.11.9/python-3.11.9-embed-amd64.zip",
            "https://www.python.org/ftp/python/3.11.9/python-3.11.9-embed-amd64.zip"
        ) $embedZip
        if (-not $ok) { throw "Python download failed; install Python 3.11+ manually and re-run." }
        Expand-Archive -Path $embedZip -DestinationPath $embedDir -Force
        Remove-Item -Force $embedZip -ErrorAction SilentlyContinue
    }
    $pyExe = "$embedDir\python.exe"
} else {
    $pyExe = $pyCmd.Source
}
Write-Host "[OK] Python: $pyExe" -ForegroundColor Green

# 2. Ensure win_mcp_server.py
$serverPy = Join-Path $Root "win_mcp_server.py"
if (-not (Test-Path $serverPy)) {
    $ok = Get-FileWithMirrors @(
        "https://cdn.jsdelivr.net/gh/Glace678/kritika123@main/tools/win_cloud_mcp/win_mcp_server.py",
        "https://fastly.jsdelivr.net/gh/Glace678/kritika123@main/tools/win_cloud_mcp/win_mcp_server.py",
        "https://gcore.jsdelivr.net/gh/Glace678/kritika123@main/tools/win_cloud_mcp/win_mcp_server.py",
        "https://ghproxy.net/https://raw.githubusercontent.com/Glace678/kritika123/main/tools/win_cloud_mcp/win_mcp_server.py",
        "https://gh-proxy.com/https://raw.githubusercontent.com/Glace678/kritika123/main/tools/win_cloud_mcp/win_mcp_server.py",
        "https://raw.githubusercontent.com/Glace678/kritika123/main/tools/win_cloud_mcp/win_mcp_server.py"
    ) $serverPy
    if (-not $ok) { throw "Failed to fetch win_mcp_server.py" }
}

# 3. Persistent strong Bearer Token
$tokenFile = Join-Path $Root "mcp_token.txt"
if (Test-Path $tokenFile) {
    $token = (Get-Content $tokenFile -Raw).Trim()
} else {
    $bytes = New-Object byte[] 24
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $token = [Convert]::ToBase64String($bytes).Replace("+","-").Replace("/","_").TrimEnd("=")
    Set-Content -Path $tokenFile -Value $token -Encoding ASCII
}

# 4. Stop any previous local MCP listener on the same port and launch fresh server
$env:MCP_HOST = "127.0.0.1"
$env:MCP_PORT = "$Port"
$env:MCP_TOKEN = $token
$env:MCP_WORKDIR = $Root
$mcpLog = Join-Path $Root "mcp_server.log"
$mcpErr = Join-Path $Root "mcp_server.err.log"
$mcpProc = Start-Process -FilePath $pyExe -ArgumentList "`"$serverPy`"" -WorkingDirectory $Root -WindowStyle Hidden -RedirectStandardOutput $mcpLog -RedirectStandardError $mcpErr -PassThru

$ready = $false
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Milliseconds 250
    try {
        $h = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 2
        if ($h.ok) { $ready = $true; break }
    } catch { }
}
if (-not $ready) { throw "MCP server failed to listen on 127.0.0.1:$Port. Check $mcpErr" }
Write-Host "[OK] Local MCP running on http://127.0.0.1:$Port/mcp" -ForegroundColor Green

function Start-CloudflaredTunnel([string]$BinPath, [string]$LogFile) {
    if (-not (Test-Path $BinPath)) {
        $ok = Get-FileWithMirrors @(
            "https://ghproxy.net/https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe",
            "https://gh-proxy.com/https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe",
            "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
        ) $BinPath
        if (-not $ok) { return $null }
    }
    Remove-Item -Force $LogFile -ErrorAction SilentlyContinue
    $p = Start-Process -FilePath $BinPath -ArgumentList "tunnel --no-autoupdate --protocol http2 --url http://127.0.0.1:$Port" -WindowStyle Hidden -RedirectStandardError $LogFile -PassThru
    for ($i = 0; $i -lt 45; $i++) {
        Start-Sleep -Milliseconds 500
        if ($p.HasExited) { return $null }
        if (Test-Path $LogFile) {
            $txt = Get-Content $LogFile -Raw -ErrorAction SilentlyContinue
            if ($txt -match 'https://[a-z0-9-]+\.trycloudflare\.com') {
                return @{ Proc = $p; Url = $Matches[0]; Mode = "cloudflared-http2" }
            }
        }
    }
    try { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue } catch { }
    return $null
}

function Start-SshProvider([string]$Mode, [string]$ArgStr, [string]$UrlRegex, [string]$LogFile) {
    $ssh = (Get-Command ssh.exe -ErrorAction SilentlyContinue).Source
    if (-not $ssh) { return $null }
    Remove-Item -Force $LogFile -ErrorAction SilentlyContinue
    $p = Start-Process -FilePath $ssh -ArgumentList $ArgStr -WindowStyle Hidden -RedirectStandardOutput $LogFile -PassThru
    for ($i = 0; $i -lt 35; $i++) {
        Start-Sleep -Milliseconds 500
        if ($p.HasExited) { return $null }
        if (Test-Path $LogFile) {
            $txt = Get-Content $LogFile -Raw -ErrorAction SilentlyContinue
            if ($txt -match $UrlRegex) {
                return @{ Proc = $p; Url = $Matches[0]; Mode = $Mode }
            }
        }
    }
    try { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue } catch { }
    return $null
}

$tun = $null
try {
    if ($Tunnel -in @("auto", "cloudflared")) {
        Write-Host "[Tunnel] Starting Cloudflare HTTP/2 tunnel ..." -ForegroundColor Yellow
        $tun = Start-CloudflaredTunnel (Join-Path $Root "cloudflared.exe") (Join-Path $Root "tunnel_cf.log")
    }
    if (-not $tun -and $Tunnel -in @("auto", "ssh")) {
        Write-Host "[Tunnel] Trying built-in SSH tunnel (localhost.run) ..." -ForegroundColor Yellow
        $tun = Start-SshProvider "ssh-localhost.run" "-n -T -o StrictHostKeyChecking=no -o UserKnownHostsFile=NUL -o BatchMode=yes -o ServerAliveInterval=30 -R 80:127.0.0.1:$Port nokey@localhost.run" 'https://[a-z0-9.-]+\.lhr\.life' (Join-Path $Root "tunnel_lhr.log")
    }
    if (-not $tun -and $Tunnel -in @("auto", "ssh", "pinggy")) {
        Write-Host "[Tunnel] Trying 443-port SSH tunnel (pinggy.io) ..." -ForegroundColor Yellow
        $tun = Start-SshProvider "ssh-pinggy-443" "-n -T -p 443 -o StrictHostKeyChecking=no -o UserKnownHostsFile=NUL -o ServerAliveInterval=30 -R 0:127.0.0.1:$Port a.pinggy.io" 'https://[a-z0-9-]+\.(?:free\.pinggy\.net|a\.free\.pinggy\.link|run\.pinggy-free\.link)' (Join-Path $Root "tunnel_pinggy.log")
    }
    if (-not $tun) { throw "All tunnels (Cloudflare / localhost.run / Pinggy:443) failed. Check internet/firewall." }

    $pub = $tun.Url.TrimEnd("/")
    $info = @"
================ WINDOWS CLOUD PC MCP READY ($($tun.Mode)) ================
Streamable HTTP MCP URL : $pub/mcp
SSE MCP URL (带令牌)     : $pub/sse?token=$token
Bearer Token            : $token
Health Check            : $pub/health

--- 标准 MCP 客户端配置 (JSON) ---
{
  "mcpServers": {
    "win-cloud-pc": {
      "url": "$pub/mcp",
      "headers": { "Authorization": "Bearer $token" }
    }
  }
}

--- 若 Dot 通过命令行/curl 调用该 Win11 测试机 ---
curl -sS -X POST "$pub/mcp" -H "Authorization: Bearer $token" -H "Content-Type: application/json" -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"system_info","arguments":{}}}'
===========================================================================
"@
    $infoFile = Join-Path $Root "DOT_CONNECT_INFO.txt"
    Set-Content -Path $infoFile -Value $info -Encoding UTF8
    try { Set-Clipboard -Value $info } catch { }
    Write-Host $info -ForegroundColor Green
    Write-Host "已自动复制到剪贴板并保存至 $infoFile 。保持此窗口开启即可，按 Ctrl+C 停止服务。" -ForegroundColor Cyan
    while (-not $mcpProc.HasExited -and -not $tun.Proc.HasExited) { Start-Sleep -Seconds 2 }
} finally {
    if ($tun -and $tun.Proc -and -not $tun.Proc.HasExited) { Stop-Process -Id $tun.Proc.Id -Force -ErrorAction SilentlyContinue }
    if ($mcpProc -and -not $mcpProc.HasExited) { Stop-Process -Id $mcpProc.Id -Force -ErrorAction SilentlyContinue }
    Write-Host "[Stopped] MCP server and tunnel cleaned up." -ForegroundColor Yellow
}
