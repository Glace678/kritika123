"""【模块职责】为明确授权的本机 FE126 文件调用正式原生切割，返回两个封闭预览网格。
【上游入口与下游输出】沿用工坊回环服务；接受文件字节和有限切平面，不接受路径。
【线程模型与不变量】后端启动时固定原生库；请求串行，原生只读句柄不跨请求。
【安全修改指南】默认关闭；保持原文件、原预览、场景碎裂协议和现有网络边界不变。
"""
from ctypes import CDLL, byref
from hashlib import sha256
from pathlib import Path
from time import perf_counter_ns
import hmac
import json
import math
import os
import re
import sys

from kritika_skin_addon import parse_mesh_bytes
from zenith_physics import vector
from zenith_physics_slice import Handle, configure as configure_abi, part, prepare
from zenith_geometry import reply


ROOT = Path(__file__).resolve().parent
RESULT = "/zenith/cut-result"
PAGE = "/zenith/cut"
SCRIPT = "/zenith-cut.js"
HEX = re.compile(r"[a-f0-9]{64}")
FILE_LIMIT = 512 * 1024
LIBRARY_LIMIT = 8 * 1024 * 1024


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_library(path, digest):
    require(sys.platform == "linux" and hasattr(os, "memfd_create"), "仅支持当前 Linux 工坊切割库")
    require(path.name == "libkritika_physics_next.so", "切割库名称不符")
    with path.open("rb") as source:
        image = source.read(LIBRARY_LIMIT + 1)
    require(0 < len(image) <= LIBRARY_LIMIT and hmac.compare_digest(sha256(image).hexdigest(), digest),
            "切割库摘要不符")
    return image


def activate_library(image):
    import fcntl

    fd = os.memfd_create("zenith-approved-cut", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    try:
        require(os.write(fd, image) == len(image), "切割库快照未完整写入")
        # Linux uapi/linux/fcntl.h; some Python builds omit these exported constants.
        seals = 0x0f  # F_SEAL_SEAL | F_SEAL_SHRINK | F_SEAL_GROW | F_SEAL_WRITE
        add = getattr(fcntl, "F_ADD_SEALS", 1033)
        get = getattr(fcntl, "F_GET_SEALS", 1034)
        fcntl.fcntl(fd, add, seals)
        require(fcntl.fcntl(fd, get) & seals == seals, "切割库快照未成功封存")
        return CDLL(f"/proc/self/fd/{fd}"), fd
    except BaseException:
        os.close(fd)
        raise


def configure(path=None, digest=None, meshes=()):
    pins = frozenset(meshes)
    if path is None and digest is None and not pins:
        return None
    require(path is not None and digest is not None and HEX.fullmatch(digest) is not None,
            "必须提供显式本机切割库和 SHA-256")
    require(1 <= len(pins) <= 16 and all(HEX.fullmatch(pin) is not None for pin in pins),
            "必须显式允许 1 至 16 份本机 FE126 摘要")
    binary, fd = activate_library(read_library(path, digest))
    try:
        configure_abi(binary)
        return Service(binary, fd, digest, pins)
    except BaseException:
        os.close(fd)
        raise


def approved_mesh(blob):
    parsed = parse_mesh_bytes(blob)
    count, faces = parsed["vertex_count"], parsed["triangle_count"]
    require(not parsed["has_skin"] and 4 <= count <= 512 and 4 <= faces <= 1024,
            "仅支持容量内静态 FE126 网格")
    indices = parsed["indices"]
    points = [list(point) for point in parsed["positions"]]
    triangles = [list(indices[i:i + 3]) for i in range(0, len(indices), 3)]
    require(all(abs(value) <= 1000 for point in points for value in point), "原顶点超出工坊尺度")
    return dict(positions=points, triangles=triangles, normals=[list(row) for row in parsed["normals"]],
                uv=[list(row) for row in parsed["uvs"]])


def checked_plane(values):
    require(len(values) == 4 and all(math.isfinite(x) and abs(x) <= 1000 for x in values), "切平面无效")
    require(.5 <= math.hypot(*values[:3]) <= 2., "法向长度需在 0.5 至 2 之间")
    return vector(values, 4)


def mesh_part(items, label):
    return dict(side=label, positions=items["positions"], triangles=items["triangles"],
                capBegin=items["cap_begin"], volume=items["volume"], loops=items["loops"], holes=items["holes"])


def slice_once(native, mesh, plane):
    vertices, faces = prepare(mesh)
    # 未提交法线或 UV 的合法源保留默认零属性；只发送实际输出坐标/索引/盖面。
    handle = Handle()
    started = perf_counter_ns()
    code = native.kpu_mesh_slice(vertices, len(vertices), faces, len(faces), plane, byref(handle))
    elapsed = perf_counter_ns() - started
    try:
        require(code == 1 and handle, "未得到两个闭合半体；网格开口、方向不符或切面未穿过")
        lower, upper = [part(native, handle, side) for side in range(2)]
        return [mesh_part(lower, "lower"), mesh_part(upper, "upper")], elapsed
    finally:
        if handle:
            native.kpu_mesh_release(handle)


class Service:
    def __init__(self, native, fd, digest, pins):
        self.native = native
        self.fd = fd
        self.artifact = digest
        self.pins = pins

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def result(self, blob, values):
        digest = sha256(blob).hexdigest()
        if digest not in self.pins:
            raise PermissionError("网格摘要未获本机授权")
        mesh = approved_mesh(blob)
        for field in ("normals", "uv"):
            if not mesh[field]:
                del mesh[field]
        halves, elapsed = slice_once(self.native, mesh, checked_plane(values))
        typed = dict(schema="kritika-workshop-sealed-cut-v1", operator="kpu_mesh_slice",
                     scope="authorized offline Workshop only", sourceSha256=digest, nativeSha256=self.artifact,
                     plane=values, abiWallNs=elapsed, halves=halves)
        payload = json.dumps(typed, separators=(",", ":"), allow_nan=False)
        body = payload.encode("utf-8")
        return dict(payload=payload, sha256=sha256(body).hexdigest(),
                    integrityScope="payload digest only; authorized by same-origin local Workshop")


def get(handler):
    if handler.path == "/zenith" and handler.server.zenith_cut is not None:
        page = (ROOT / "zenith.html").read_bytes()
        section = b"<p><a href='/zenith/cut'>Local FE126 sealed mesh cut</a></p>"
        page = page.replace(b"</h1>", b"</h1>" + section, 1)
        handler.reply(page, "text/html; charset=utf-8")
        return True
    if handler.path not in (PAGE, SCRIPT):
        return False
    if handler.server.zenith_cut is None:
        handler.send_error(404)
        return True
    if handler.path == PAGE:
        handler.reply((ROOT / "zenith_cut.html").read_bytes(), "text/html; charset=utf-8")
    else:
        handler.reply((ROOT / "zenith_cut.js").read_bytes(), "application/javascript")
    return True


def bounded_body(handler, size):
    # Content-Length is already capped. A slow local upload may not monopolize the serial Workshop.
    connection = handler.connection
    old = connection.gettimeout()
    connection.settimeout(3.0)
    deadline = perf_counter_ns() + 3_000_000_000
    body = bytearray()
    try:
        while len(body) < size:
            left = (deadline - perf_counter_ns()) / 1.e9
            if left <= 0:
                raise TimeoutError("FE126 文件传输超时")
            connection.settimeout(left)
            part_bytes = handler.rfile.read1(min(16384, size - len(body)))
            if not part_bytes:
                break
            body.extend(part_bytes)
        return bytes(body)
    finally:
        connection.settimeout(old)


def request(handler, service):
    origin = "http://127.0.0.1:" + str(handler.server.server_port)
    if handler.headers.get_all("Origin", ()) != [origin]:
        raise PermissionError("切割提交必须来自已启用的本机工坊页面")
    require(handler.headers.get_content_type() == "application/octet-stream", "需要经选择的 FE126 字节")
    lengths = handler.headers.get_all("Content-Length", ())
    planes = handler.headers.get_all("X-Zenith-Cut-Plane", ())
    require(not handler.headers.get("Transfer-Encoding"), "切割要求固定长度上传")
    require(len(lengths) == len(planes) == 1 and len(lengths[0]) <= 7 and len(planes[0]) <= 128,
            "请求缺少唯一的容量或切平面")
    size = int(lengths[0])
    require(0 < size <= FILE_LIMIT, "FE126 文件超过容量")
    values = [float(value) for value in planes[0].split(",")]
    checked_plane(values)
    blob = bounded_body(handler, size)
    require(len(blob) == size, "FE126 文件截断")
    return service.result(blob, values)


def post(handler):
    if handler.path != RESULT:
        return False
    service = handler.server.zenith_cut
    if service is None:
        handler.send_error(404)
        return True
    try:
        reply(handler, request(handler, service))
    except PermissionError as error:
        reply(handler, {"error": str(error)}, 403)
    except (ValueError, ArithmeticError, RuntimeError, OSError):
        reply(handler, {"error": "切面或已授权网格无法安全预览"}, 422)
    return True
