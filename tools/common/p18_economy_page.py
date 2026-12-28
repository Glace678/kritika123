"""【职责】将离线经济样本的原表数值、真实报告期间及合成逐日账本画成一页。
【上下游】economy-lab 载入有序数据库行；给本机浏览器输出可展开表格和同一区间折线。
【不变量】图表、末日标签和逐日表格必须对应同一批行；图片不代表真实玩家物价。
【修改指南】365 日和 730 日都要核对首尾坐标；保留未成交品沿用价格的说明。"""

from html import escape

STYLE = (
    "body{font:16px system-ui,sans-serif;margin:0 auto;padding:2rem;max-width:780px;"
    "background:#f7f5ef;color:#243127}\n"
    "h1{font:2.5rem serif;margin:.4rem 0} small{letter-spacing:.12em}svg{width:100%;background:#fff}\n"
    "table{border-collapse:collapse;width:100%;"
    "font-variant-numeric:tabular-nums}td,th{text-align:right;padding:.35rem;"
    "border-bottom:1px solid #ccc}\n"
    ".scroll{overflow:auto} summary{cursor:pointer} "
)


def cash_caption(proof):
    opening = proof.get("opening_cash")
    if opening is None or opening["actors"] is None:
        return "合成人数未登记；期初现金未独立核对"
    return f'{opening["actors"]} 个合成人物，期初钱包共 {opening["registered"]:,} 金币，已与首日核对'


def write_page(path, proof, days):
    key = proof["native"]
    first_day, last_day = days[0]["day"], days[-1]["day"]
    span = max(1, last_day - first_day)
    values = [x["cpi"] for x in days]
    high, low = max(115, max(values)), min(85, min(values))

    def y(v):
        return 215 - 185 * (v - low) / (high - low)

    points = " ".join(
        f"{20 + (row['day'] - first_day) * 660 / span:.2f},{y(row['cpi']):.2f}" for row in days
    )
    last = proof["last"]
    coverage = proof["observed_price_coverage"]
    traded = coverage["all_three_traded_days"]
    carried = coverage["carried_price_days"]
    no_trade = coverage["no_trade_days"]
    curve = f'<polyline points="{points}" fill="none" stroke="#065c56" stroke-width="2.6"/>'
    cells = "".join(
        f"<tr><td>{x['day']}</td><td>{x['quest']}</td><td>{x['drops']}</td>"
        f"<td>{x['vendor']}</td><td>{x['fees']}</td><td>{x['trades']}</td>"
        f"<td>{x['closing']}</td><td>{x['cpi']:.2f}</td></tr>"
        for x in days
    )
    html = f"""<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>原版经济对照室</title>
<style>{STYLE}</style><main><small>KRITIKA　/　原表实验 13</small>
<h1>经济对照室</h1><p>原版普通函数与独立情景分开显示。不读取玩家，不改变原价、掉率或保底。</p>
<h2>原版数值采样</h2><p>Lv.{key["level"]} · {escape(key["grade"])} · +{key["step"]}：普通物品售价
{key["common"]:g}；装备售价 {key["equip"]:g}；常规部位强化函数返回 {key["enhance"]:.6g}（未假定游戏取整）。</p>
<h2>{len(days)} 日合成市场</h2><p>{escape(proof["scenario"])} · {cash_caption(proof)} · 首日固定篮值 = 100。
三种商品均成交 {traded} 天，有沿用价 {carried} 天，其中完全无成交 {no_trade} 天。
未成交商品沿用上次参考价，首日无成交时使用原表起价。
绿色带为 88–112，不是强制限价。超带 {proof["outside_12pct_days"]} 天；末日 {last["cpi"]:.2f}。</p>
<svg viewBox="0 0 700 240" role="img" aria-label="{len(days)} 日合成消费价格指数折线"><rect x="20" y="{y(112):.2f}"
width="660" height="{y(88) - y(112):.2f}" fill="#d9ebd4"/>{curve}
<text x="20" y="236">第 {first_day} 日</text><text x="680" y="236" text-anchor="end">第 {last_day} 日</text></svg>
<details><summary>展开逐日现金守恒账本</summary><div class="scroll"><table><thead><tr>
<th>日</th><th>任务</th><th>掉落</th><th>出售</th><th>已扣费</th><th>成交笔数</th><th>期末</th><th>CPI</th>
</tr></thead><tbody>{cells}</tbody></table></div></details></main></html>"""
    with path.open("x", encoding="utf-8") as stream:
        stream.write(html)
