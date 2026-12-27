"""【模块职责】用本机有沙箱的 Chromium 实点工坊快门并验证有区分度的拓扑、选帧和蒙皮。
【上游入口与下游输出】只用自有几何夹具与现有进程内工坊；浏览器下载仅保存在新临时目录。
【线程模型与不变量】单 HTTP 服务及后台快门，阻断页面的非回环请求，不安装或下载浏览器。
【安全修改指南】使用已验证的本机浏览器，不关沙箱；此证据不是原生游戏画面。
"""

import argparse
from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import tempfile
import threading

import numpy as np
from PIL import Image

from test_zenith_workshop_shutter import server
from zenith.mesh.analytic import sphere
from zenith.mesh.native import Surface
from zenith.mesh.refine import refine
from zenith.mesh.rig import Motion, posed
from zenith.optics.tiled_photo import fitted


def own_lod_motion():
    points, faces, uv = sphere(5, 8, irregular=.9, azimuth_bias=.83)
    points *= [.76, 1.4, .53]
    points[2, 1] += .15
    # Angle the coarse, closed shape between rings so the old LOD crop differs by a visible pixel.
    pitch = np.deg2rad(18.)
    roll = np.deg2rad(22.5)
    cp, sp = np.cos(pitch), np.sin(pitch)
    cr, sr = np.cos(roll), np.sin(roll)
    turn_x = np.array([[1., 0., 0.], [0., cp, -sp], [0., sp, cp]])
    turn_z = np.array([[cr, -sr, 0.], [sr, cr, 0.], [0., 0., 1.]])
    points = points @ (turn_z @ turn_x).T
    normals = points / np.linalg.norm(points, axis=1)[:, None]
    weights = np.repeat([[.4, .6]], len(points), axis=0)
    material = np.zeros(len(faces), dtype=np.int64)
    model = Surface("Self-owned two-joint test", "", points, normals, faces,
                    uv, weights, np.arange(2), material, True)
    skin = np.repeat(np.eye(4)[None, None, :, :], 4, axis=0).reshape((2, 2, 4, 4))
    turn = np.deg2rad(62.)
    cosine, sine = np.cos(turn), np.sin(turn)
    skin[1, 0, :2, :2] = [[cosine, -sine], [sine, cosine]]
    skin[1, 1, :2, :2] = [[cosine, sine], [-sine, cosine]]
    skin[1, 1, 0, 3] = .22
    original = sha256(points.tobytes()).hexdigest()
    return Motion(model, skin, ("owned-one", "owned-two"), 30.,
                  {"frames": 2, "sourceSha256": {"ownedProceduralSource": original}})


def framing_witness(motion, refined):
    base = motion.source.positions
    posed_surface = posed(refined, motion.skin[1])
    width, height = 640, 360
    independently_normalized = base_anchor(base, posed_surface.positions)
    projected = diagnostic_projection(independently_normalized, width, height)
    vertices = posed_surface.positions
    old, *_ = fitted(refined.positions, vertices, refined.faces, width, height)
    actual, *_ = fitted(refined.positions, vertices, refined.faces, width, height, reference=base)
    np.testing.assert_allclose(actual, projected[refined.faces], atol=1e-12, rtol=0.)
    shift = float(np.max(np.abs(old[..., :2] - actual[..., :2])))
    assert shift > 1., "fixture did not distinguish the old LOD auto-framing"
    return shift


def base_anchor(points, vertices):
    low = points.min(axis=0)
    high = points.max(axis=0)
    return (vertices - (low + high) / 2) / np.linalg.norm(high - low)


def diagnostic_projection(points, width, height):
    theta = 9. * np.pi / 180.
    x = width / 2 + points[:, 0] * 1.01 * height
    y = height / 2 + (np.cos(theta) * points[:, 1] - np.sin(theta) * points[:, 2]) * 1.01 * height
    z = .5 - .5 * (np.sin(theta) * points[:, 1] + np.cos(theta) * points[:, 2])
    return np.stack((x, y, z), axis=1)


@contextmanager
def workshop(motion):
    with server(0, (motion, {})) as app:
        thread = threading.Thread(target=app.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{app.server_port}"
        finally:
            app.shutdown()
            thread.join(timeout=5)


def page_for(chromium, base):
    context = chromium.new_context(accept_downloads=True, viewport={"width": 1250, "height": 900})
    def loopback(route):
        if route.request.url.startswith(base + "/"):
            route.continue_()
        else:
            route.abort()
    context.route("**/*", loopback)
    return context, context.new_page()


def activate_motion(page, base):
    from playwright.sync_api import expect

    page.goto(base + "/zenith", wait_until="domcontentloaded")
    expect(page.locator("#recover-motion")).not_to_have_attribute("hidden", "")
    page.locator("summary").filter(has_text="原件动作定格").click()
    page.locator("#recover-motion").click()
    expect(page.locator("#motion-frame")).to_be_enabled(timeout=20000)


def pose(page, frame, method, version, vertices):
    from playwright.sync_api import expect

    if int(page.locator("#motion-frame").input_value()) != frame:
        locator = page.locator("#motion-frame")
        locator.focus()
        key = "Home"
        if frame == 1:
            key = "End"
        locator.press(key)
    if page.locator("#motion-method").input_value() != method:
        page.locator("#motion-method").select_option(method)
    expect(page.locator("#motion-clock")).to_contain_text(f"{frame + 1} / 2 帧", timeout=20000)
    expect(page.locator("#motion-clock")).to_contain_text(method.upper(), timeout=20000)
    page.locator("#mesh-version").select_option(version)
    expect(page.locator("#metrics")).to_contain_text(f"{vertices} 顶点", timeout=20000)


def photo(page, base, directory, index, frame, method, version):
    from playwright.sync_api import expect

    button = page.locator("#shutter-take")
    route = base + "/zenith/shutter"
    with page.expect_request(lambda request: request.url == route and request.method == "POST") as event:
        button.click()
    data = event.value.post_data_json
    assert data["frame"] == frame and data["method"] == method and data["version"] == version
    link = page.locator("#shutter-download")
    expect(link).to_be_visible(timeout=120000)
    expect(page.locator("#shutter-report")).to_contain_text(f"授权帧 {frame + 1} · {method.upper()}")
    with page.expect_download() as event:
        link.click()
    download = event.value
    assert download.suggested_filename == "zenith-8k-diagnostic.png"
    file = directory / f"fixture-{index}.png"
    download.save_as(file)
    raw = file.read_bytes()
    with Image.open(BytesIO(raw)) as image:
        assert image.format == "PNG" and image.mode == "RGB" and image.size == (7680, 4320)
        image.verify()
    return sha256(raw).hexdigest()


def witness(chromium, base, directory, motion, refined):
    context, page = page_for(chromium, base)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    try:
        activate_motion(page, base)
        source_count = len(motion.source.positions)
        refined_count = len(refined.positions)
        assert refined_count > source_count
        cases = ((0, "lbs", "source", source_count), (0, "lbs", "refined", refined_count),
                 (1, "lbs", "refined", refined_count), (1, "dqs", "refined", refined_count))
        photos = []
        for index, (frame, method, version, vertices) in enumerate(cases):
            pose(page, frame, method, version, vertices)
            photos.append(photo(page, base, directory, index, frame, method, version))
        assert not errors, errors
        assert len(set(photos)) == len(cases), "LOD, frame, or skinning choice lost in the real export"
        return photos
    finally:
        context.close()


def meshlet_witness(browser, base):
    import json

    context, page = page_for(browser, base)
    try:
        page.goto(base + "/zenith", wait_until="domcontentloaded")
        measured = page.evaluate(MESHLET_CHECK)
        print("MESHLET_WITNESS", json.dumps(measured, sort_keys=True), flush=True)
        assert measured["visible_triangles"] > 0 and measured["culled_triangles"] > 0
        assert measured["source_views"] == 0, "per-visible-triangle temporary input views"
        return measured
    finally:
        context.close()


MESHLET_CHECK = """async () => {
  const { DemoMeshlets } = await import('/zenith-meshlet.js');
  const { source } = await (await fetch('/zenith/sample')).json();
  class TracedIndices extends Uint16Array {
    subarray(begin, end) {
      this.views++;
      return super.subarray(begin, end);
    }
  }
  const indices = new TracedIndices(source.indices);
  indices.views = 0;
  const points = new Float32Array(source.positions);
  const batch = new DemoMeshlets(points, indices);
  const normals = [];
  for (let i = 0; i < indices.length; i += 3) {
    const [a, b, c] = [indices[i], indices[i + 1], indices[i + 2]].map(x => x * 3);
    const u = [0, 1, 2].map(x => points[b + x] - points[a + x]);
    const v = [0, 1, 2].map(x => points[c + x] - points[a + x]);
    normals.push([u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]]);
  }
  const bytes = [], samples = 121;
  let visible = 0, culled = 0;
  for (let k = 0; k < samples; k++) {
    const yaw = k * .173, pitch = Math.sin(k * .31) * 1.43;
    const look = [-Math.sin(yaw) * Math.cos(pitch), Math.sin(pitch), Math.cos(yaw) * Math.cos(pitch)];
    const frame = batch.visible(yaw, pitch);
    let cursor = 0;
    for (let face = 0; face < normals.length; face++) {
      const start = face * 3;
      if (frame.indices[cursor] === indices[start] && frame.indices[cursor + 1] === indices[start + 1]
          && frame.indices[cursor + 2] === indices[start + 2]) {
        cursor += 3;
        continue;
      }
      const n = normals[face];
      if (n[0] * look[0] + n[1] * look[1] + n[2] * look[2] >= 0) {
        throw Error('front-facing authored triangle disappeared');
      }
      culled++;
    }
    if (cursor !== frame.indices.length) throw Error('source face order changed');
    visible += cursor / 3;
    bytes.push(new Uint32Array([cursor, frame.skipped]), frame.indices.slice());
  }
  const joined = await new Blob(bytes).arrayBuffer();
  const hash = await crypto.subtle.digest('SHA-256', joined);
  const digest = [...new Uint8Array(hash)].map(x => x.toString(16).padStart(2, '0')).join('');
  return {poses: samples, faces: normals.length, visible_triangles: visible, culled_triangles: culled,
          source_views: indices.views, ordered_index_bytes: joined.byteLength, sha256: digest};
}"""


def photo_lifecycle(browser, base):
    import json

    context, page = page_for(browser, base)
    try:
        page.goto(base + "/zenith", wait_until="domcontentloaded")
        result = page.evaluate(PHOTO_LIFECYCLE)
        print("PHOTO_LIFECYCLE", json.dumps(result, sort_keys=True), flush=True)
        assert result["pending_keeps_new_notice"], "a previous frame replaced the current notice"
        assert result["closed_after_draw_failure"] == 1, "decoded frame survived failed drawing"
        assert result["bitmap_wrong_size"] == 0, "the fixture did not decode a real PNG"
        assert result["kept_after_temporary"], "a transient error unbound the action"
        assert result["retry_selectable"], "the action could not be retried"
        assert result["removed_on_gone"], "released local motion remained bound"
        assert result["temporal_button_enabled"], "the photo control remained blocked"
    finally:
        context.close()


PHOTO_LIFECYCLE = """async () => {
  const {takeTemporalPhoto, choosePhotoAction, updatePhotoActions} = await import('/zenith-view-photo.js');
  const {state, viewSession, photoMotions} = await import('/zenith-view-session.js');
  const dom = id => document.getElementById(id);
  const report = dom('temporal-report'), picture = dom('temporal-picture');
  const originalFetch = globalThis.fetch, getContext = picture.getContext;
  const savedClose = ImageBitmap.prototype.close;
  const canvas = document.createElement('canvas');
  canvas.width = 2; canvas.height = 2;
  const image = canvas.toDataURL('image/png').split(',')[1];
  let resolveOld, mode = 'pending', closed = 0, wrongSize = 0;
  const json = (data, status=200) => Response.json(data, {status});
  const first = {token: 'self-owned-previous', frame: 0, faceOnly: true};
  const next = {token: 'self-owned-current', frame: 1, faceOnly: true};
  globalThis.fetch = (url, ...options) => {
    const path = new URL(url, location.href).pathname;
    if (path.startsWith('/zenith/temporal-photo/self-owned-')) {
      if (mode === 'pending') return new Promise(resolve => resolveOld = resolve);
      return Promise.resolve(json({image, mode: 'owned', historyPixels: 4}));
    }
    if (path.startsWith('/zenith/pose/self-owned-action/')) {
      if (mode === 'gone') return Promise.resolve(json({code:'motion-gone', error:'released'},404));
      return Promise.resolve(json({error:'still restarting'},503));
    }
    return originalFetch.call(globalThis, url, ...options);
  };
  try {
    state.motion = first;
    const pending = takeTemporalPhoto();
    if (!resolveOld) throw Error('the previous photo did not enter its request');
    state.motion = next;
    report.value = 'notice from current owned pose';
    resolveOld(json({error:'older request failed'},503));
    await pending;
    const kept = report.value === 'notice from current owned pose';
    mode = 'draw-failure';
    ImageBitmap.prototype.close = function() {
      if (this.width !== 2 || this.height !== 2) wrongSize++;
      closed++;
      return savedClose.call(this);
    };
    picture.getContext = () => ({drawImage() { throw Error('controlled draw failure'); }});
    await takeTemporalPhoto();
    if (report.value !== 'controlled draw failure') throw Error('did not reach the draw failure');
    const action = 'owned-retry';
    state.motion = null;
    viewSession.photoEntries = [{id: action, label: 'owned demo'}];
    const attach = () => { photoMotions.set(action, {token: 'self-owned-action', frame: 0, method: 'lbs'});
                          updatePhotoActions(); dom('photo-action').value = action; };
    mode = 'temporary'; attach();
    await choosePhotoAction({target: dom('photo-action')});
    const keptAction = photoMotions.has(action);
    const canRetry = !dom('photo-action').disabled && dom('photo-action').value === '';
    mode = 'gone'; attach();
    await choosePhotoAction({target: dom('photo-action')});
    return {pending_keeps_new_notice:kept,closed_after_draw_failure:closed,bitmap_wrong_size:wrongSize,
            kept_after_temporary:keptAction,retry_selectable:canRetry,removed_on_gone:!photoMotions.has(action),
            temporal_button_enabled:!dom('temporal-take').disabled};
  } finally {
    globalThis.fetch = originalFetch;
    ImageBitmap.prototype.close = savedClose;
    picture.getContext = getContext;
  }
}"""


def clip_action_lifecycle(browser, base):
    import json

    context, page = page_for(browser, base)
    try:
        activate_motion(page, base)
        result = page.evaluate(CLIP_ACTION_LIFECYCLE)
        print("CLIP_ACTION_LIFECYCLE", json.dumps(result, sort_keys=True), flush=True)
        assert result["stopped_on_selection"], "choosing a pose left the previous clip stuck on pause"
        assert result["kept_current_notice"], "the previous clip's late failure replaced the current notice"
    finally:
        context.close()


CLIP_ACTION_LIFECYCLE = """async () => {
  const {toggleClip, stopClip} = await import('/zenith-view-motion.js');
  const {state, status, viewSession, photoMotions} = await import('/zenith-view-session.js');
  const {choosePhotoAction, updatePhotoActions} = await import('/zenith-view-photo.js');
  const originalFetch = globalThis.fetch;
  const original = state.motion, next = 'owned-clip-switch';
  let entered, sendLate;
  const awaitingFrame = new Promise(ready => { entered = ready; });
  globalThis.fetch = (url, ...options) => {
    const path = new URL(url, location.href).pathname;
    if (path.startsWith('/zenith/pose/' + original.token + '/')) {
      return new Promise(resolve => { sendLate = resolve; entered(); });
    }
    if (path.startsWith('/zenith/pose/' + next + '/')) {
      return Promise.resolve(Response.json({error: 'temporary chosen pose failure'}, {status: 503}));
    }
    return originalFetch.call(globalThis, url, ...options);
  };
  try {
    toggleClip();
    await Promise.race([awaitingFrame, new Promise((_, fail) => setTimeout(() => fail(Error('no frame')), 5000))]);
    viewSession.photoEntries = [{id: next, label: 'owned second pose'}];
    photoMotions.set(next, {token: next, frame: 0, method: 'lbs'});
    updatePhotoActions();
    const select = document.getElementById('photo-action');
    select.value = next;
    await choosePhotoAction({target: select});
    const stopped = !viewSession.clipPlayback &&
      document.getElementById('motion-play').textContent === '播放已验证动作';
    status.textContent = 'notice for the selected pose';
    sendLate(Response.json({error: 'previous clip failed late'}, {status: 503}));
    await new Promise(resolve => setTimeout(resolve, 0));
    return {stopped_on_selection: stopped, kept_current_notice: status.textContent === 'notice for the selected pose'};
  } finally {
    stopClip();
    globalThis.fetch = originalFetch;
  }
}"""


def run_witnesses(browser, base, args, folder, motion, refined, shift):
    if not args.meshlet_only:
        photo_lifecycle(browser, base)
        clip_action_lifecycle(browser, base)
    if args.photo_lifecycle_only:
        return
    meshlet_witness(browser, base)
    if args.meshlet_only:
        return
    destination = Path(folder)
    if args.save_photos:
        destination = args.save_photos
        destination.mkdir(exist_ok=False)
    photos = witness(browser, base, destination, motion, refined)
    print(f"Browser {browser.version}: {len(photos)} distinct selected LOD/frame/skinning PNGs")
    print(f"Previous 640×360 projection shifted by {shift:.3f} px; original framing matches oracle")
    print("Ordered SHA-256:", " ".join(photos))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium", type=Path, required=True, help="Existing verified local Chromium executable")
    parser.add_argument("--work", type=Path, required=True, help="Existing scratch directory")
    parser.add_argument("--meshlet-only", action="store_true",
                        help="Only real-browser authored-mesh visibility")
    parser.add_argument("--photo-lifecycle-only", action="store_true",
                        help="Only real-browser local capture and retry status")
    parser.add_argument("--save-photos", type=Path,
                        help="Save the four verified exports in a new directory instead of deleting them")
    args = parser.parse_args()
    if args.save_photos and (args.photo_lifecycle_only or args.meshlet_only):
        parser.error("--save-photos requires the full export test")
    try:
        from playwright.sync_api import sync_playwright
    except ModuleNotFoundError:
        parser.error("Optional browser witness requires the separately installed Playwright package")
    motion = own_lod_motion()
    refined = shift = None
    if not (args.meshlet_only or args.photo_lifecycle_only):
        refined, _ = refine(motion.source)
        shift = framing_witness(motion, refined)
    switches = ["--disable-background-networking", "--disable-component-update"]
    with tempfile.TemporaryDirectory(prefix="zenith-ui-witness-", dir=args.work) as folder:
        with workshop(motion) as base, sync_playwright() as suite:
            browser = suite.chromium.launch(executable_path=str(args.chromium.resolve()), headless=True,
                                            chromium_sandbox=True, args=switches)
            try:
                run_witnesses(browser, base, args, folder, motion, refined, shift)
            finally:
                browser.close()


if __name__ == "__main__":
    main()
