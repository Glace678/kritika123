"""【模块职责】验证真实 Chromium 访问授权工坊切面入口、双侧绘制和原界面不回退。
【上游入口与下游输出】固定原生库与 H113 创作网格；输出可复查 PNG、正确性与实际调用耗时。
【线程模型与不变量】每轮启动独立现有工坊 CLI，浏览器只允许当前回环地址。
【安全修改指南】摘要校验不是服务器签名，红灯样本不应被重新定义为通过。
"""
import argparse
from base64 import b64decode
from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
from itertools import product
import json
from pathlib import Path
import re
import select
import subprocess
import sys

from PIL import Image
from playwright.sync_api import expect, sync_playwright

from test_zenith_cut import FIXTURE_SHA, authored, verify_output
from zenith_cut import approved_mesh

MESH_SHA = FIXTURE_SHA
ENTRY = "/zenith/cut"
RESPONSE = "/zenith/cut-result"
LINK = "Local FE126 sealed mesh cut"
ROOT = "127.0.0.1"
LANDING = "/zenith"
FRAME = [0, 0, 1, 0]


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def checksum(data):
    return sha256(data).hexdigest()


@contextmanager
def workshop(args, pins):
    options = [sys.executable, "-B", args.project / "model_viewer_upgrade/p9_workshop.py", "--port", "0"]
    if pins:
        options += ["--cut-library", args.library, "--cut-library-sha256", args.library_sha256]
        for digest in pins:
            options += ["--cut-mesh-sha256", digest]
    case = "opt-in" if pins else "default"
    log = args.output / f"workshop-{case}.stderr"
    with log.open("xb") as stderr:
        with subprocess.Popen(options, stdout=subprocess.PIPE, stderr=stderr) as server:
            try:
                require(bool(select.select([server.stdout], [], [], 20)[0]), "Workshop port not declared")
                line = server.stdout.readline().decode("ascii", errors="replace").strip()
                match = re.fullmatch(r"Open (http://127\.0\.0\.1:[1-9][0-9]{0,4})/", line)
                require(match is not None, "Workshop startup failure; see " + str(log))
                yield match[1], server.pid
            finally:
                if server.poll() is None:
                    server.terminate()
                    server.wait(timeout=10)


def old_strike(args):
    source = dict(seed=6326, pillar=dict(center=[6.4, 1.5, 6.4], half=[.30, .80, .28]),
                  frames=[None, None, {"from": [5., 1.5, 6.4], "to": [7.5, 1.5, 6.4], "impulse": 10}, None])
    command = args.project / "tools/zenith_physics.py"
    cmd = [sys.executable, "-B", command, "scene-strike", "--library", args.library]
    result = subprocess.run(cmd, input=json.dumps(source).encode(), capture_output=True, check=True, timeout=30)
    decoded = json.loads(result.stdout)
    require(decoded["operator"] == "scene-strike" and len(decoded["shards"]) == 20, "historic CLI scene absent")
    return result.stdout


def accept_file(page, selector, blob, name, mime="application/octet-stream"):
    page.locator(selector).set_input_files(dict(name=name, mimeType=mime, buffer=blob))


def snapshot(page, selector):
    raw = page.locator(selector).evaluate("(canvas) => canvas.toDataURL('image/png')")
    decoded = b64decode(raw.split(",", 1)[1], validate=True)
    pixels = Image.open(BytesIO(decoded)).convert("RGBA")
    return decoded, pixels


def orange(pixel):
    return pixel[0] >= 245 and 125 <= pixel[1] <= 155 and pixel[2] < 60


def cap_pixels(image):
    width, height = image.size
    require((width, height) == (720, 560), "incomplete framebuffer")
    # For ±Z plane at d=0 these rays sample cut origin and author annulus x≈±0.50.
    window_y = range(277, 284)
    middle = list(map(image.getpixel, product(range(357, 364), window_y)))
    rim_columns = (*range(255, 262), *range(458, 465))
    rims = list(map(image.getpixel, product(rim_columns, window_y)))
    count = sum(orange(pixel) for pixel in image.getdata())
    require(count > 1000 and len(set(image.getdata())) > 4, "native cap or actual geometry is missing on canvas")
    require(not any(map(orange, middle)) and sum(map(orange, rims)) > 25, "annular cap filled the genuine bore")
    return dict(orange=count, center_orange=0, annulus_samples=sum(map(orange, rims)),
                rgba_sha256=checksum(image.tobytes()))


def complete_doc(result, mesh, plane, library_sha):
    value = result.json()
    raw = value["payload"].encode()
    require(checksum(raw) == value["sha256"], "response integrity differed")
    doc = json.loads(raw)
    require(doc["schema"] == "kritika-workshop-sealed-cut-v1" and doc["operator"] == "kpu_mesh_slice",
            "wrong typed operator")
    require(doc["sourceSha256"] == MESH_SHA and doc["nativeSha256"] == library_sha and doc["plane"] == plane,
            "certified input, binary or request scope mismatch")
    require(type(doc["abiWallNs"]) is int and doc["abiWallNs"] > 0, "raw native time absent")
    require([row["side"] for row in doc["halves"]] == ["lower", "upper"], "incorrect signed sides")
    proof = verify_output(mesh, doc["halves"], plane)
    return dict(payload_sha256=value["sha256"], raw_abi_wall_ns=doc["abiWallNs"], **proof)


def submit(page, base, status):
    with page.expect_response(lambda response: response.url == base + RESPONSE) as received:
        page.get_by_role("button", name="计算两个封闭半体").click()
    response = received.value
    require(response.status == status and response.request.all_headers().get("origin") == base,
            f"normal same-origin result differed: HTTP {response.status}")
    return response


def positive(page, base, blob, mesh, target, library_sha):
    view = page.locator("#cut-report")
    blank = [checksum(snapshot(page, label)[1].tobytes()) for label in ("#lower", "#upper")]
    accept_file(page, "#cut-file", blob, "authored-annulus.Mesh")
    response = submit(page, base, 200)
    expect(view).to_contain_text("两个独立网格")
    receipt = complete_doc(response, mesh, FRAME, library_sha)
    require(receipt["holes"] == 1 and receipt["loops"] == 2, "actual rim/hole was not proven")
    receipt["pixels"] = []
    for label in ("lower", "upper"):
        document, image = snapshot(page, "#" + label)
        receipt["pixels"].append(cap_pixels(image))
        (target / f"horizontal-{label}.png").write_bytes(document)
    return blank, receipt


def alternate(page, base, mesh, baseline, library_sha):
    page.locator("#cut-x").fill(".3")
    page.locator("#cut-d").fill(".115")
    result = submit(page, base, 200)
    expect(page.locator("#cut-report")).to_contain_text("两个独立网格")
    receipt = complete_doc(result, mesh, [.3, 0, 1, .115], library_sha)
    hashes = [checksum(snapshot(page, label)[1].tobytes()) for label in ("#lower", "#upper")]
    require(all(value != before["rgba_sha256"] for value, before in zip(hashes, baseline["pixels"], strict=True)),
            "a half failed to redraw for a new real cut")
    receipt["rgba_sha256"] = hashes
    return receipt


def negative(page, base, raw, mesh_open, blank):
    # Unapproved variant is still valid FE126 geometry with a different source identity.
    controls = (("unapproved", raw[:-1] + bytes([raw[-1] ^ 1]), 0, 403),
                ("disjoint", raw, 7, 422), ("open", mesh_open, 0, 422))
    view = page.locator("#cut-report")
    page.locator("#cut-x").fill("0")
    statuses = {}
    for label, blob, offset, status in controls:
        accept_file(page, "#cut-file", blob, f"{label}.Mesh")
        page.locator("#cut-d").fill(str(offset))
        response = submit(page, base, status)
        expect(view).to_contain_text(response.json()["error"])
        for i, panel in enumerate(("#lower", "#upper")):
            require(checksum(snapshot(page, panel)[1].tobytes()) == blank[i], "stale half after rejection")
        statuses[label] = response.status
    return statuses


def ordinary(page, base, blob, expected):
    response = page.goto(base + LANDING)
    require(response is not None and response.ok, "normal Workshop page unavailable")
    require(page.get_by_role("link", name=LINK).count() == int(expected), "legacy landing opt-in drift")
    with page.expect_response(lambda item: item.url.endswith("/zenith/inspect")) as uploaded:
        accept_file(page, "#mesh-file", blob, "authored-source.Mesh")
    report = uploaded.value.json()["source"]
    require(report["sourceSha256"] == MESH_SHA, "ordinary inspect no longer parses source")
    return checksum(json.dumps(report, sort_keys=True, separators=(",", ":")).encode()), response.body()


def legacy(page, base, old):
    body = page.goto(base + "/zenith/scene-strike").body()
    accept_file(page, "#scene-file", old, "legacy-hit.json", "application/json")
    expect(page.locator("#scene-report")).to_contain_text("碎片 20")
    data, pixels = snapshot(page, "#scene-view")
    require(len(set(pixels.getdata())) > 4, "unrelated old fracture display stopped")
    return [checksum(body), checksum(data), checksum(pixels.tobytes())]


def browser_case(browser, base, blob, old, enabled, mesh, opened, args):
    external, errors = [], []
    with browser.new_context(viewport={"width": 1440, "height": 1000}) as context:
        def route(request):
            if request.request.url.startswith(base + "/"):
                request.continue_()
            else:
                external.append(request.request.url)
                request.abort()

        context.route("**/*", route)
        page = context.new_page()
        page.on("pageerror", lambda failure: errors.append(str(failure)))
        normal, landing = ordinary(page, base, blob, enabled)
        old_scene = legacy(page, base, old)
        if enabled:
            page.goto(base + LANDING)
            page.get_by_role("link", name=LINK).click()
            require(page.url == base + ENTRY, "did not navigate through the real Workshop link")
            blank, primary = positive(page, base, blob, mesh, args.output, args.library_sha256)
            other = alternate(page, base, mesh, primary, args.library_sha256)
            rejected = negative(page, base, blob, opened, blank)
            results = dict(horizontal=primary, tilted=other, rejected=rejected)
        else:
            require(page.goto(base + ENTRY).status == 404, "cut tool enabled by default")
            results = {}
        require(not external and not errors, f"browser errors or external requests: {errors}, {external}")
        return normal, landing, old_scene, results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--library-sha256", required=True)
    for name in ("chromium", "library", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    args.project = Path(__file__).resolve().parents[1]
    args.output.mkdir(exist_ok=False)
    blob = authored()
    mesh = approved_mesh(blob)
    require(checksum(blob) == MESH_SHA and re.fullmatch("[a-f0-9]{64}", args.library_sha256), "fixed pins absent")
    with args.library.open("rb") as source:
        image = source.read(8 * 1024 * 1024 + 1)
    require(len(image) <= 8 * 1024 * 1024 and checksum(image) == args.library_sha256, "exact native pin differs")
    opened = authored(True)
    old = old_strike(args)
    records, server_pids = [], []
    with sync_playwright() as suite:
        browser = suite.chromium.launch(executable_path=str(args.chromium), headless=True, chromium_sandbox=True,
            args=["--disable-background-networking", "--disable-component-update", "--use-angle=swiftshader",
                  "--enable-unsafe-swiftshader", "--disk-cache-size=1", "--media-cache-size=1"])
        for pins in ([], [MESH_SHA, checksum(opened)]):
            with workshop(args, pins) as (base, pid):
                server_pids.append(pid)
                records.append(browser_case(browser, base, blob, old, bool(pins), mesh, opened, args))
        version = browser.version
        browser.close()
    first, second = records
    fragment = b"<p><a href='/zenith/cut'>Local FE126 sealed mesh cut</a></p>"
    require(first[0] == second[0] and first[1] == second[1].replace(fragment, b"", 1) and first[2] == second[2],
            "legacy source or scene pixels differ")
    summary = dict(scope="actual Linux Workshop; not retail or GV67", chromium=version, workshop_pids=server_pids,
                   legacy_source_sha256=first[0], legacy_scene=first[2], default_cut=404,
                   external_requests=0, **second[3])
    (args.output / "receipt.json").write_text(json.dumps(summary, sort_keys=True, indent=2) + "\n")
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
