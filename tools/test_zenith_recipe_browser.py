"""【模块职责】驱动真实本机工坊，核对配方搜索、依赖循环和缺记录提示。
【上游入口与下游输出】输入授权导出、独立摘要和测试 ID；输出简短浏览器回执。
【线程模型与不变量】临时工坊仅回环，测试不启动游戏、不访问网盘、不读写玩家库。
【安全修改指南】真实夹具由服务端输出提供，不要将商业数据写进本仓库。
"""
import argparse
from contextlib import contextmanager
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
from urllib.error import HTTPError
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
URL = re.compile(r"Open (http://127\.0\.0\.1:[0-9]+/)\n")


def require(ok, reason):
    if not ok:
        raise AssertionError(reason)


@contextmanager
def workshop(client, params):
    command = [sys.executable, "-B", client / "model_viewer_upgrade/p9_workshop.py", *params]
    process = subprocess.Popen(command, cwd=client, stdout=subprocess.PIPE, text=True, encoding="utf-8")
    lines = queue.Queue()
    read = threading.Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True)
    read.start()
    try:
        announcement = lines.get(timeout=25)
        match = URL.fullmatch(announcement)
        require(match is not None, "loopback workshop did not start")
        yield match.group(1).removesuffix("/")
    finally:
        process.terminate()
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=8)
        read.join(timeout=1)
        process.stdout.close()


def query(page, mode, value):
    page.locator("#recipe-mode").select_option(mode)
    page.locator("#recipe-query").fill(value)
    page.locator("#recipe-submit").click()


def navigate(page, address):
    page.goto(address + "/zenith", wait_until="domcontentloaded")
    page.get_by_role("link", name="查看本地配方图鉴", exact=True).click()
    expect(page.get_by_role("heading", name="本地配方图鉴", exact=True)).to_be_visible()
    expect(page.locator("#recipe-submit")).to_be_enabled()


def cycle(page, opts):
    query(page, "product", opts.loop_product)
    output = page.locator(f"#recipe-results > li[data-recipe-id='{opts.loop_recipe}']")
    expect(output).to_have_count(1)
    label = re.compile(re.escape(opts.loop_ingredient) + r"(?:〔[^〕]+〕)? ×")
    ingredient = output.get_by_role("listitem").filter(has_text=label)
    expect(ingredient.first).to_be_visible()
    ingredient.first.get_by_text("展开上游配方", exact=False).click()
    expect(output.get_by_text("循环依赖；不重复展开", exact=True).first).to_be_visible()
    expect(output.get_by_text("配方 " + opts.loop_back_recipe, exact=False).first).to_be_visible()
    query(page, "ingredient", opts.loop_ingredient)
    next_button = page.get_by_role("button", name="下一页", exact=True)
    previous_button = page.get_by_role("button", name="上一页", exact=True)
    expect(next_button).to_be_enabled()
    pages = 1
    while output.count() == 0 and next_button.is_enabled() and pages < 100:
        next_button.click()
        pages += 1
    expect(output).to_have_count(1)
    require(pages > 1, "real ingredient should exercise later results")
    expect(previous_button).to_be_enabled()
    previous_button.click()
    expect(output).to_have_count(0)
    next_button.click()
    expect(output).to_have_count(1)
    match = re.fullmatch(r"匹配 (\d+) 条。", page.locator("#recipe-match").text_content())
    require(match is not None, "missing ingredient match count")
    return int(match.group(1)), pages


def unresolved(page, opts):
    query(page, "product", opts.unresolved_product)
    item = page.locator("#recipe-results").get_by_text(opts.unresolved_ingredient + "〔未解析定义〕", exact=False)
    expect(item.first).to_be_visible()
    query(page, "product", "no-such-first-party-recipe-6d734e")
    expect(page.locator("#recipe-match")).to_have_text("匹配 0 条。")
    expect(page.locator("#recipe-results > li")).to_have_count(0)


def verify_browser(opts, address):
    offsite = []
    errors = []

    def local_only(route):
        address_seen = route.request.url
        if address_seen.startswith(address + "/"):
            route.continue_()
        else:
            offsite.append(address_seen)
            route.abort()

    with sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=opts.browser, chromium_sandbox=True,
                                         args=["--disable-background-networking", "--use-angle=swiftshader",
                                               "--enable-unsafe-swiftshader"])
        try:
            context = browser.new_context()
            context.route("**/*", local_only)
            page = context.new_page()
            page.on("pageerror", lambda error: errors.append(str(error)))
            navigate(page, address)
            counters = cycle(page, opts)
            unresolved(page, opts)
        finally:
            browser.close()
    require(not offsite and not errors, "unexpected external request or page error")
    return counters


def check_wrong_pin(client, source):
    expected_bad_sha = "0" * 64
    run = subprocess.run(
        [sys.executable, "-B", client / "model_viewer_upgrade/p9_workshop.py",
         "--recipe-catalog", source, "--recipe-catalog-sha256", expected_bad_sha],
        cwd=client, capture_output=True, text=True, timeout=25, check=False,
    )
    require(run.returncode != 0 and "recipe export does not match" in run.stderr,
            "workshop accepted a different recipe file SHA-256")
    require("Open http://" not in run.stdout, "invalid recipe source bound an endpoint")


def verify_default(client):
    with workshop(client, []) as address:
        try:
            with urlopen(address + "/zenith/recipes-data", timeout=4):
                raise AssertionError("unconfigured data route should not exist")
        except HTTPError as error:
            require(error.code == 404, "unexpected unconfigured status")


def parse():
    options = argparse.ArgumentParser(description=__doc__)
    options.add_argument("--client", type=Path, default=ROOT)
    options.add_argument("--browser", type=Path, required=True)
    options.add_argument("--catalogue", type=Path, required=True)
    options.add_argument("--sha256", required=True)
    for name in ("loop-product", "loop-ingredient", "loop-recipe", "loop-back-recipe",
                 "unresolved-product", "unresolved-ingredient"):
        options.add_argument("--" + name, required=True)
    return options.parse_args()


def main():
    opts = parse()
    require(opts.loop_recipe.isascii() and opts.loop_recipe.isdigit(), "numeric fixture recipe ID")
    client = opts.client.resolve(strict=True)
    verify_default(client)
    source = opts.catalogue.resolve(strict=True)
    check_wrong_pin(client, source)
    supplied = ["--recipe-catalog", source, "--recipe-catalog-sha256", opts.sha256]
    with workshop(client, supplied) as address:
        matches, reached = verify_browser(opts, address)
    print("workshopNavigation=true productSearch=true ingredientSearch=true pages=true cycleStops=true "
          "unresolvedBadge=true noFileDefault404=true pinMismatchRefused=true externalRequests=0 pageErrors=0 "
          f"ingredientMatches={matches} pageContainingFixture={reached}")


if __name__ == "__main__":
    main()
