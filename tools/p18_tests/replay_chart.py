"""【模块职责】验证本机回放固定曲线不会随相同轨道的播放重复绘制。
【上游入口与下游输出】真实回放工坊浏览器页面；记录像素等价及实际画布调用计数。
【线程模型与不变量】切换轨道和画布尺寸仍必须重绘，不改变录像、战斗或商业客户端。
【安全修改指南】用既有回放媒体烟测复核实际 Edge 画布和切换行为。"""

import json

def chart_redraw_lifecycle(page):
    """Keep the current full-resolution plot while scrubbing, but redraw for a different track or canvas."""
    page.locator("#mode").select_option("free")
    page.locator("#track").select_option("0")
    page.locator("#seek").press("Home")
    page.locator('#arena[data-frame="0"][data-focus="0"]').wait_for()
    page.evaluate("""() => {
      const context = document.getElementById('chart').getContext('2d');
      const original = context.fillRect.bind(context);
      window.replayChartPaints = 0;
      context.fillRect = (...args) => {
        if (args[0] === 0 && args[1] === 0) window.replayChartPaints++;
        return original(...args);
      };
    }""")
    canvas = page.locator("#chart")
    snapshot = canvas.evaluate("node => node.toDataURL()")
    for frame in range(1, 7):
        page.locator("#next").click()
        page.locator(f'#arena[data-frame="{frame}"][data-focus="0"]').wait_for()
        assert canvas.evaluate("node => node.toDataURL()") == snapshot
    stable_paints = page.evaluate("window.replayChartPaints")
    page.locator("#track").select_option("1")
    page.locator('#arena[data-frame="6"][data-focus="1"]').wait_for()
    changed_paints = page.evaluate("window.replayChartPaints") - stable_paints
    canvas.evaluate("node => {node.width += 1;}")
    page.locator("#next").click()
    page.locator('#arena[data-frame="7"][data-focus="1"]').wait_for()
    resized_paints = page.evaluate("window.replayChartPaints") - stable_paints - changed_paints
    exact = page.evaluate("""async () => {
      const actual = document.getElementById('chart');
      const expected = document.createElement('canvas');
      expected.width = actual.width; expected.height = actual.height;
      const {chart} = await import('./plot.js');
      const stats = await fetch('timeline').then(response => response.json());
      chart(expected, stats, 1);
      return actual.toDataURL() === expected.toDataURL();
    }""")
    actual = dict(stable_paints=stable_paints, focus_change_paints=changed_paints,
                  resize_paints=resized_paints, exact_pixels=exact)
    print("REPLAY_CHART_LIFECYCLE", json.dumps(actual), flush=True)
    assert actual == dict(stable_paints=0, focus_change_paints=1, resize_paints=1, exact_pixels=True), actual
    return actual
