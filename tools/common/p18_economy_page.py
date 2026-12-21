"""离线图：三秒看懂一个真值样本和合成 CPI，保留每日账簿的可审查 CSV 格式表。"""

from html import escape


def write_page(path, proof, days):
    key = proof["native"]
    values = [x["cpi"] for x in days]
    high, low = max(115, max(values)), min(85, min(values))

    def y(v):
        return 215 - 185 * (v - low) / (high - low)

    points = " ".join(
        f"{20 + i * 660 / 364:.2f},{y(v):.2f}" for i, v in enumerate(values)
    )
    last = proof["last"]
    cells = "".join(
        f"<tr><td>{x['day']}</td><td>{x['quest']}</td><td>{x['drops']}</td>"
        f"<td>{x['vendor']}</td><td>{x['fees']}</td><td>{x['trades']}</td>"
        f"<td>{x['closing']}</td><td>{x['cpi']:.2f}</td></tr>"
        for x in days
    )
    html = f"""<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>原版经济对照室</title>
<style>body{{font:16px system-ui,sans-serif;margin:0 auto;padding:2rem;max-width:780px;background:#f7f5ef;color:#243127}}
h1{{font:2.5rem serif;margin:.4rem 0}} small{{letter-spacing:.12em}}svg{{width:100%;background:#fff}}
table{{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}}td,th{{text-align:right;padding:.35rem;border-bottom:1px solid #ccc}}
.scroll{{overflow:auto}} summary{{cursor:pointer}} </style><main><small>KRITIKA　/　原表实验 13</small>
<h1>经济对照室</h1><p>原版普通函数与独立情景分开显示。不读取玩家，不改变原价、掉率或保底。</p>
<h2>原版数值采样</h2><p>Lv.{key["level"]} · {escape(key["grade"])} · +{key["step"]}：普通物品售价
{key["common"]:g}；装备售价 {key["equip"]:g}；常规部位强化函数返回 {key["enhance"]:.6g}（未假定游戏取整）。</p>
<h2>365 日合成市场</h2><p>{escape(proof["scenario"])} · 24 个合成人物 · 首日已成交篮子 = 100。
绿色带为 88–112，不是强制限价。超带 {proof["outside_12pct_days"]} 天；末日 {last["cpi"]:.2f}。</p>
<svg viewBox="0 0 700 240" role="img" aria-label="365 日成交消费价格指数折线"><rect x="20" y="{y(112):.2f}"
width="660" height="{y(88) - y(112):.2f}" fill="#d9ebd4"/><polyline points="{points}" fill="none" stroke="#065c56" stroke-width="2.6"/>
<text x="20" y="236">第 1 日</text><text x="616" y="236">第 365 日</text></svg>
<details><summary>展开逐日现金守恒账本</summary><div class="scroll"><table><thead><tr>
<th>日</th><th>任务</th><th>掉落</th><th>出售</th><th>已扣费</th><th>成交笔数</th><th>期末</th><th>CPI</th>
</tr></thead><tbody>{cells}</tbody></table></div></details></main></html>"""
    with path.open("x", encoding="utf-8") as stream:
        stream.write(html)
