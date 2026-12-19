"""【模块职责】为原本机模型浏览器提供显式、限时的一次性摄影棚交接。
【上游入口与下游输出】启动端只传经过授权的松散原始网格和剪辑；浏览器仅提交模型编号。
【线程模型与不变量】新增路由和既有工坊串行化；旧本机接口仍交原处理器。
【安全修改指南】禁止从网页接收路径或原件散列；不调用旧归档索引或实包读取。
"""

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
from pathlib import PurePosixPath
import re
import secrets
import threading
import time
from zipfile import BadZipFile, ZipFile

import numpy as np

from zenith.mesh.rig import load
from zenith_face_material import approved, unique_fields

PREFIX = "/zenith-legacy/"
SOURCE_LIMIT = 8 * 1024 * 1024
BODY_LIMIT = 128
GRANT_LIFETIME = 45.0
GRANT_LIMIT = 4
GRANT = re.compile(r"[A-Za-z0-9_-]{32}\Z")
LEGACY_TAG = b'<div class="sb-header">'
CLOSE_BODY = b"</body>"
PICKER = (b'<button type="button" id="zenith-owned-select">Offline studio: selected owned model</button>'
          b'<p id="zenith-owned-status"></p><script src="/zenith-legacy/select.js" defer></script>')
STUDIO = (b'<p id="zenith-owned-status"></p><script src="/zenith-legacy/import.js" defer></script>')


def need(value, reason):
    if not value:
        raise ValueError(reason)


def digest(data):
    return sha256(data).hexdigest()


def loose_path(value):
    need(type(value) is str and 0 < len(value) <= 400, "Expected explicit loose model")
    normalized = value.replace("\\", "/")
    parts = normalized.split("/")
    need(all(part and part not in (".", "..") for part in parts)
         and ":" not in normalized and all(ord(ch) >= 32 for ch in normalized), "Invalid loose model")
    return str(PurePosixPath(normalized))


def topology(uv, indices):
    texels = np.asarray(uv, dtype="<f4")
    raw = np.asarray(indices)
    need(raw.ndim in (1, 2) and raw.size <= 3072 and raw.size > 0 and raw.size % 3 == 0
         and np.issubdtype(raw.dtype, np.integer), "Invalid owner index buffer")
    need(texels.size == raw.size * 2 and np.isfinite(texels).all()
         and np.array_equal(raw.reshape(-1), np.arange(raw.size)), "Shape differs from approved source")
    return digest(texels.reshape(-1).tobytes() + raw.astype("<u4").reshape(-1).tobytes())


@dataclass(frozen=True)
class LocalConsent:
    repository_source: str
    repository_file: str
    mesh_sha256: str
    topology_sha256: str
    zip_bytes: bytes


def configure_consent(owner_zip, owner_material, source_name, relative_mesh, expressions):
    if owner_zip is None:
        need(owner_material is None, "Owner material requires its selected ZIP")
        return None
    material = approved(owner_material)
    need(expressions is not None, "Need the existing authorized Action table")
    catalog, bindings = expressions
    need(catalog["source_sha256"] == material["expression_sha256"]
         and bindings.get(material["sources"]["anim"]) == material["action"], "Unbound approved action")
    need(type(owner_zip) is bytes and 0 < len(owner_zip) <= SOURCE_LIMIT, "Wrong local owner ZIP size")
    need(type(source_name) is str and 0 < len(source_name) <= 64, "Wrong repository source")
    with ZipFile(BytesIO(owner_zip)) as check:
        members = check.infolist()
        names = [item.filename for item in members]
        descriptors = [name for name in names if name.endswith("_owner_rig_descriptor.json")]
        need(0 < len(names) == len(set(names)) <= 512 and len(descriptors) == 1, "Ambiguous owner ZIP")
        need(sum(item.file_size for item in members) <= SOURCE_LIMIT, "Owner ZIP expands too far")
    motion = load(BytesIO(owner_zip), descriptors[0])
    need(motion.report["sourceSha256"] == material["sources"]
         and motion.report["descriptorSha256"] == material["descriptor_sha256"],
         "Selected owner clip or source mismatches approval")
    stamp = topology(motion.source.uv, motion.source.faces)
    need(stamp == material["topology_uv_sha256"], "Owner UV topology no longer matches")
    return LocalConsent(source_name, loose_path(relative_mesh), material["sources"]["mesh"], stamp, owner_zip)


class Broker:
    def __init__(self, consent, repository, clock=time.monotonic, *, verified_loose_loader=None):
        self.consent = consent
        self.repo = repository
        self.clock = clock
        self.verified_loose_loader = verified_loose_loader
        self.tokens = {}

    def match(self, item):
        if not isinstance(item, dict) or item.get("kind") != "file":
            return False
        return (item.get("source") == self.consent.repository_source
                and loose_path(item.get("path")) == self.consent.repository_file)

    def issue(self, model_id):
        need(type(model_id) is int and 0 <= model_id < 2**31, "Unknown model selection")
        item = self.repo.get_model_entry(model_id)
        need(self.match(item), "Not the approved loose model")
        need(callable(self.verified_loose_loader), "Installed viewer has no verified loose-snapshot adapter")
        snapshot = {key: item[key] for key in ("id", "kind", "source", "path")}
        # The supplied reader must use its authorized snapshot, never a second legacy ID dispatch.
        pixels = self.verified_loose_loader(snapshot.copy())
        current = self.repo.get_model_entry(model_id)
        need(self.match(current) and all(current[key] == value for key, value in snapshot.items()),
             "Selected model changed during load")
        need(pixels.get("snapshot_sha256") == self.consent.mesh_sha256
             and topology(pixels["uvs"], pixels["indices"]) == self.consent.topology_sha256,
             "Legacy parsed mesh changed since approval")
        now = self.clock()
        self.tokens = {tag: until for tag, until in self.tokens.items() if until > now}
        if len(self.tokens) >= GRANT_LIMIT:
            del self.tokens[next(iter(self.tokens))]
        tag = secrets.token_urlsafe(24)
        self.tokens[tag] = now + GRANT_LIFETIME
        return tag

    def consume(self, tag):
        need(type(tag) is str and GRANT.fullmatch(tag), "Unknown local selection")
        until = self.tokens.pop(tag, 0.)
        need(until > self.clock(), "Selection expired or already used")
        return self.consent.zip_bytes


def insert_once(body, marker, extra, before=False):
    need(body.count(marker) == 1, "Original viewer template has changed")
    placement = extra + marker if before else marker + extra
    return body.replace(marker, placement)


def request_field(handler, expected):
    need(handler.headers.get("Origin") == f"http://127.0.0.1:{handler.server.server_port}",
         "Missing approved loopback origin")
    need(handler.headers.get_content_type() == "application/json", "Expected bounded selection body")
    length = int(handler.headers.get("Content-Length", "0"))
    need(0 < length <= BODY_LIMIT, "Invalid selection size")
    raw = json.loads(handler.rfile.read(length), object_pairs_hook=unique_fields)
    need(type(raw) is dict and set(raw) == {expected}, "Unexpected selection fields")
    return raw[expected]


def bridge(legacy, studio, repo, consent, old_home=None, studio_home=None, scripts=None, *,
           verified_loose_loader=None):
    if consent is None:
        return legacy
    lock = threading.RLock()
    need(callable(verified_loose_loader), "Studio opt-in requires a verified loose-snapshot loader")
    broker = Broker(consent, repo, verified_loose_loader=verified_loose_loader)
    need(type(old_home) is bytes and type(studio_home) is bytes and isinstance(scripts, dict),
         "Need the installed viewer templates and first-party scripts")
    need(set(scripts) == {"select.js", "import.js"} and all(type(v) is bytes for v in scripts.values()),
         "Unknown first-party script pair")
    home = insert_once(old_home, LEGACY_TAG, PICKER)
    workbench = insert_once(studio_home, CLOSE_BODY, STUDIO, before=True)

    class Handler(studio, legacy):
        def do_GET(self):
            if not self.local():
                return self.send_error(403)
            path = self.path.partition("?")[0]
            if path in ("/", "/index.html"):
                return legacy._send_bytes(self, home, "text/html; charset=utf-8", {"Cache-Control": "no-store"})
            if path == "/zenith":
                return self.reply(workbench, "text/html; charset=utf-8")
            if path.startswith(PREFIX):
                script = scripts.get(path.removeprefix(PREFIX))
                if script is None:
                    return self.send_error(404)
                return self.reply(script, "application/javascript")
            if path.startswith("/zenith"):
                with lock:
                    return studio.do_GET(self)
            return legacy.do_GET(self)

        def do_POST(self):
            if not self.local():
                return self.send_error(403)
            if self.path not in (PREFIX + "select", PREFIX + "claim"):
                if self.path.startswith("/zenith/"):
                    with lock:
                        return studio.do_POST(self)
                return legacy.do_POST(self)
            try:
                with lock:
                    if self.path == PREFIX + "select":
                        token = broker.issue(request_field(self, "modelId"))
                        body = json.dumps({"grant": token}).encode()
                        return self.reply(body, "application/json")
                    payload = broker.consume(request_field(self, "grant"))
                    return self.reply(payload, "application/zip")
            except (ValueError, KeyError, TypeError, OSError, BadZipFile):
                return self.reply(b'{"error":"No eligible local model selection"}', "application/json", 404)

    return Handler
