"""真实 Chromium 读取自有闭合网格，改变分段与冷却值，核对两张画布的实际像素不同。"""

from contextlib import contextmanager
import hashlib, json, os, re, signal, subprocess, sys
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def workshop(lib, sha):
    path = ROOT / "model_viewer_upgrade/p9_workshop.py"
    env = dict(os.environ, PYTHONPATH=str(ROOT) + os.pathsep + str(path.parent))
    proc = subprocess.Popen(
        [sys.executable, "-u", str(path), "--port", "0", "--p18-prop", str(lib), sha],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        for ln in proc.stdout:
            m = re.search(r"Open (http://127[.]0[.]0[.]1:[0-9]+)", ln)
            if m:
                yield m[1]
                return
        raise RuntimeError("prop host did not start")
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def pixels(page):
    return page.locator("#view").evaluate("""c=>{
      const raw=c.getContext('2d').getImageData(0,0,c.width,c.height).data;
      let warm=0,tone=0;
      for(let i=0;i<raw.length;i+=4){if(raw[i]>raw[i+1]*1.25&&raw[i]>100)warm++;tone+=raw[i]}
      return {warm_pixels:warm,red_sum:tone};
    }""")


def observe(page, url, out):
    page.set_default_timeout(1900)
    page.goto(url + "/zenith", wait_until="domcontentloaded")
    page.get_by_role("link", name="道具剖面室").click()
    page.locator("#status").filter(has_text="2 个封闭实体").wait_for()
    a = page.locator("#status").inner_text()
    page.locator("#depth").select_option("3")
    page.locator("#status").filter(has_text="4 个封闭实体").wait_for()
    info = page.locator("#status").inner_text()
    hot = pixels(page)
    page.screenshot(path=str(out / "prop-workshop.png"))
    page.locator("#cool").press("End")
    cold = pixels(page)
    if hot["warm_pixels"] < 150 or hot["red_sum"] == cold["red_sum"]:
        raise ValueError("no observable independent surface cooling")
    return dict(home_link=True, first=a, third=info, hot=hot, cold=cold)


def main():
    lib = Path(sys.argv[1]).resolve()
    out = Path(sys.argv[2])
    sha = hashlib.sha256(lib.read_bytes()).hexdigest()
    with workshop(lib, sha) as url, sync_playwright() as p:
        b = p.chromium.launch(
            executable_path=str(Path(sys.argv[3]).resolve()),
            chromium_sandbox=True,
            headless=True,
            args=["--disable-background-networking", "--disable-component-update"],
        )
        try:
            doc = observe(b.new_page(viewport={"width": 890, "height": 730}), url, out)
            doc["chromium"] = b.version
        finally:
            b.close()
    doc["screenshot_sha256"] = hashlib.sha256(
        (out / "prop-workshop.png").read_bytes()
    ).hexdigest()
    (out / "browser.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
