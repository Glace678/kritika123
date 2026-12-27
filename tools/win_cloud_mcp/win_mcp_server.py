# 【模块职责】为远程 AI 代理提供 Windows 云电脑 MCP 服务（Streamable HTTP + SSE 双传输）。
# 【上游入口与下游输出】仅监听本机回环地址，经内网穿透暴露 HTTPS；强制校验 Bearer Token。
# 【线程模型与不变量】ThreadedHTTPServer 并发处理请求；每路 SSE 会话独立队列，严禁无鉴权执行命令。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅使用 Python 标准库与系统 PowerShell，修改工具定义后复测 JSON-RPC。
from __future__ import annotations
import base64, ctypes, json, os, platform, queue, secrets, shutil, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

PROTOCOL_VERSION = "2025-03-26"
SERVER_INFO = {"name": "kritika-win-cloud-mcp", "version": "1.0.0"}
TOKEN = os.environ.get("MCP_TOKEN") or secrets.token_urlsafe(24)
HOST = os.environ.get("MCP_HOST", "127.0.0.1")
PORT = int(os.environ.get("MCP_PORT", "8765"))
WORK_ROOT = Path(os.environ.get("MCP_WORKDIR", r"C:\KritikaMCP"))
WORK_ROOT.mkdir(parents=True, exist_ok=True)
SSE_SESSIONS: dict[str, queue.Queue] = {}
SSE_LOCK = threading.Lock()

TOOLS = [
    {
        "name": "run_powershell",
        "description": "Run a PowerShell command on the Windows Cloud PC and return stdout, stderr, and exit_code.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "PowerShell command or script block to execute."},
                "cwd": {"type": "string", "description": "Working directory (optional)."},
                "timeout_sec": {"type": "integer", "description": "Timeout in seconds (default 120, max 600)."},
            },
            "required": ["command"],
        },
    },
    {
        "name": "read_file",
        "description": "Read lines from a UTF-8/UTF-16 text file on the Windows Cloud PC.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "start_line": {"type": "integer", "description": "1-based start line (default 1)."},
                "end_line": {"type": "integer", "description": "1-based inclusive end line (default 200)."},
            },
            "required": ["path"],
        },
    },
    {
        "name": "write_file",
        "description": "Write UTF-8 text content to a file on the Windows Cloud PC (creates parent dirs).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "content": {"type": "string"},
                "append": {"type": "boolean"},
            },
            "required": ["path", "content"],
        },
    },
    {
        "name": "list_dir",
        "description": "List files and folders inside a directory on the Windows Cloud PC.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "max_entries": {"type": "integer"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "take_screenshot",
        "description": "Capture the desktop or a matching window as PNG and return base64 image plus file path.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window_title": {"type": "string", "description": "Optional substring of target window title."},
                "save_path": {"type": "string", "description": "Optional PNG save path."},
            },
        },
    },
    {
        "name": "system_info",
        "description": "Inspect Windows Cloud PC CPU, RAM, GPU, disk, JDK/Python/csc.exe, and running game processes.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def _ps_run(command: str, cwd: str | None = None, timeout: int = 120) -> dict:
    timeout = max(5, min(int(timeout or 120), 600))
    work_dir = cwd if cwd and Path(cwd).is_dir() else str(WORK_ROOT)
    encoded = base64.b64encode(command.encode("utf-16-le")).decode("ascii")
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
            cwd=work_dir,
            capture_output=True,
            timeout=timeout,
        )
        out = proc.stdout.decode("utf-8", errors="replace")[-32000:]
        err = proc.stderr.decode("utf-8", errors="replace")[-16000:]
        return {"exit_code": proc.returncode, "stdout": out, "stderr": err}
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or b"").decode("utf-8", errors="replace")[-16000:]
        return {"exit_code": -1, "stdout": out, "stderr": f"Timed out after {timeout}s"}


def _tool_read_file(args: dict) -> tuple[list[dict], bool]:
    p = Path(args["path"])
    if not p.is_file():
        return [{"type": "text", "text": f"File not found: {p}"}], True
    raw = p.read_bytes()
    text = raw.decode("utf-16", errors="replace") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("utf-8-sig", errors="replace")
    lines = text.splitlines()
    start = max(1, int(args.get("start_line") or 1))
    end = min(len(lines), int(args.get("end_line") or (start + 199)))
    body = "\n".join(f"{i}: {lines[i - 1]}" for i in range(start, end + 1))
    return [{"type": "text", "text": f"Lines {start}-{end} of {len(lines)}:\n{body}"}], False


def _tool_write_file(args: dict) -> list[dict]:
    p = Path(args["path"])
    p.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if args.get("append") else "w"
    with p.open(mode, encoding="utf-8", newline="\n") as fh:
        fh.write(args["content"])
    return [{"type": "text", "text": f"OK wrote {len(args['content'])} chars to {p}"}]


def _tool_list_dir(args: dict) -> tuple[list[dict], bool]:
    p = Path(args["path"])
    if not p.is_dir():
        return [{"type": "text", "text": f"Directory not found: {p}"}], True
    limit = max(1, min(int(args.get("max_entries") or 100), 500))
    rows = []
    for entry in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))[:limit]:
        kind = "DIR " if entry.is_dir() else "FILE"
        size = 0 if entry.is_dir() else entry.stat().st_size
        rows.append(f"{kind} {size:>12d}  {entry.name}")
    return [{"type": "text", "text": "\n".join(rows) or "(empty directory)"}], False


def _tool_screenshot(args: dict) -> tuple[list[dict], bool]:
    save = Path(args.get("save_path") or (WORK_ROOT / f"shot_{int(time.time())}.png"))
    save.parent.mkdir(parents=True, exist_ok=True)
    title = (args.get("window_title") or "").replace("'", "''")
    ps = f"""
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$code = 'using System; using System.Runtime.InteropServices; public struct R{{public int L,T,Ri,B;}} public static class U32{{[DllImport("user32.dll")] public static extern bool SetProcessDPIAware(); [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out R r);}}'
Add-Type -TypeDefinition $code -ErrorAction SilentlyContinue
[U32]::SetProcessDPIAware() | Out-Null
$bounds = [System.Windows.Forms.SystemInformation]::VirtualScreen
$t = '{title}'
if ($t) {{
  $p = Get-Process | Where-Object {{ $_.MainWindowHandle -ne 0 -and $_.MainWindowTitle -like "*$t*" }} | Select-Object -First 1
  if ($p) {{
    $r = New-Object R
    if ([U32]::GetWindowRect($p.MainWindowHandle, [ref]$r) -and ($r.Ri - $r.L) -gt 20) {{
      $bounds = New-Object System.Drawing.Rectangle($r.L, $r.T, ($r.Ri - $r.L), ($r.B - $r.T))
    }}
  }}
}}
$bmp = New-Object System.Drawing.Bitmap($bounds.Width, $bounds.Height)
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($bounds.Left, $bounds.Top, 0, 0, $bounds.Size)
$bmp.Save('{str(save).replace("'", "''")}', [System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose(); $bmp.Dispose()
Write-Output "$($bounds.Width)x$($bounds.Height)"
"""
    res = _ps_run(ps, timeout=30)
    if res["exit_code"] != 0 or not save.is_file():
        return [{"type": "text", "text": f"Screenshot failed: {res['stderr']}"}], True
    b64 = base64.b64encode(save.read_bytes()).decode("ascii")
    return [
        {"type": "text", "text": f"Saved {save} ({res['stdout'].strip()})"},
        {"type": "image", "data": b64, "mimeType": "image/png"},
    ], False


def _tool_system_info() -> tuple[list[dict], bool]:
    ps = r"""
$os = (Get-CimInstance Win32_OperatingSystem | Select-Object Caption, TotalVisibleMemorySize, FreePhysicalMemory)
$cpu = (Get-CimInstance Win32_Processor | Select-Object -First 1 -ExpandProperty Name)
$gpu = (Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name) -join '; '
$disks = (Get-PSDrive -PSProvider FileSystem | ForEach-Object { "$($_.Name): free=$([math]::Round($_.Free/1GB,1))GB" }) -join ', '
$procs = (Get-Process JFZR,java,KritikaLauncher,"疾风之刃" -ErrorAction SilentlyContinue | ForEach-Object { "$($_.Name)($($_.Id))" }) -join ', '
$csc = Test-Path 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$javac = (Get-Command javac -ErrorAction SilentlyContinue).Source
$git = (Get-Command git -ErrorAction SilentlyContinue).Source
Write-Output "OS=$($os.Caption) | RAM_FREE=$([math]::Round($os.FreePhysicalMemory/1MB,1))/$([math]::Round($os.TotalVisibleMemorySize/1MB,1))GB"
Write-Output "CPU=$cpu"
Write-Output "GPU=$gpu"
Write-Output "DISKS=$disks"
Write-Output "TOOLS: csc=$csc | javac=$javac | git=$git"
Write-Output "GAME_PROCS=$(if($procs){$procs}else{'NONE'})"
"""
    res = _ps_run(ps, timeout=25)
    text = res["stdout"].strip() or res["stderr"].strip()
    return [{"type": "text", "text": f"Python={sys.version.split()[0]} Host={platform.node()}\n{text}"}], res["exit_code"] != 0


def dispatch_tool(name: str, args: dict) -> tuple[list[dict], bool]:
    if name == "run_powershell":
        res = _ps_run(args["command"], args.get("cwd"), args.get("timeout_sec", 120))
        return [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}], res["exit_code"] != 0
    if name == "read_file":
        return _tool_read_file(args)
    if name == "write_file":
        return _tool_write_file(args), False
    if name == "list_dir":
        return _tool_list_dir(args)
    if name == "take_screenshot":
        return _tool_screenshot(args)
    if name == "system_info":
        return _tool_system_info()
    return [{"type": "text", "text": f"Unknown tool: {name}"}], True


def handle_rpc(msg: dict) -> dict | None:
    req_id = msg.get("id")
    method = msg.get("method", "")
    params = msg.get("params") or {}
    if method == "notifications/initialized" or req_id is None and method.startswith("notifications/"):
        return None
    if method == "initialize":
        client_ver = params.get("protocolVersion") or PROTOCOL_VERSION
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": client_ver,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        try:
            content, is_err = dispatch_tool(params.get("name", ""), params.get("arguments") or {})
            return {"jsonrpc": "2.0", "id": req_id, "result": {"content": content, "isError": is_err}}
        except Exception as exc:
            return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": str(exc)}], "isError": True}}
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


class McpHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:
        sys.stdout.write(f"[MCP] {self.address_string()} - {fmt % args}\n")
        sys.stdout.flush()

    def _authorized(self) -> bool:
        auth = self.headers.get("Authorization", "")
        if auth == f"Bearer {TOKEN}":
            return True
        qs = parse_qs(urlparse(self.path).query)
        return secrets.compare_digest((qs.get("token") or [""])[0], TOKEN)

    def _send_json(self, code: int, payload: dict | None, extra: dict | None = None) -> None:
        body = b"" if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, Mcp-Session-Id")
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_OPTIONS(self) -> None:
        self._send_json(204, None)

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/health":
            return self._send_json(200, {"ok": True, "server": SERVER_INFO})
        if not self._authorized():
            return self._send_json(401, {"error": "Unauthorized"})
        if path in ("/sse", "/mcp"):
            sid = secrets.token_hex(12)
            q: queue.Queue = queue.Queue()
            with SSE_LOCK:
                SSE_SESSIONS[sid] = q
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            try:
                endpoint = f"/messages?session_id={sid}&token={TOKEN}"
                self.wfile.write(f"event: endpoint\ndata: {endpoint}\n\n".encode("utf-8"))
                self.wfile.flush()
                while True:
                    try:
                        item = q.get(timeout=20)
                        self.wfile.write(f"event: message\ndata: {json.dumps(item, ensure_ascii=False)}\n\n".encode("utf-8"))
                    except queue.Empty:
                        self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                with SSE_LOCK:
                    SSE_SESSIONS.pop(sid, None)
            return
        self._send_json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        if not self._authorized():
            return self._send_json(401, {"error": "Unauthorized"})
        length = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(length)
        try:
            msg = json.loads(raw.decode("utf-8"))
        except Exception:
            return self._send_json(400, {"jsonrpc": "2.0", "error": {"code": -32700, "message": "Parse error"}})
        parsed = urlparse(self.path)
        reply = handle_rpc(msg)
        if parsed.path == "/messages":
            sid = (parse_qs(parsed.query).get("session_id") or [""])[0]
            with SSE_LOCK:
                q = SSE_SESSIONS.get(sid)
            if q is None:
                return self._send_json(404, {"error": "Unknown SSE session"})
            if reply is not None:
                q.put(reply)
            return self._send_json(202, {"accepted": True})
        if parsed.path in ("/mcp", "/"):
            if reply is None:
                return self._send_json(202, None)
            return self._send_json(200, reply)
        self._send_json(404, {"error": "Not found"})


def main() -> None:
    srv = ThreadingHTTPServer((HOST, PORT), McpHandler)
    print(f"WIN_MCP_READY url=http://{HOST}:{PORT}/mcp sse=http://{HOST}:{PORT}/sse token={TOKEN}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
