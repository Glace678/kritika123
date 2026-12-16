# 【模块职责】独立数值对照：70 位十进制与 Illinois 迭代，保留每位玩家期初数据同时更新。
# 【上游入口与下游输出】从练习回放取得 UID 和双边剩余生命，重算三元组，不使用 Java 的积分增量。
# 【线程模型与不变量】每次复算从新表开始，十进制精度仅在局部上下文生效。
# 【安全修改指南（供人类与轻量 AI 阅读）】按 Mark Glickman 2022 版 Glicko-2 公式，不在中间步骤舍入。
from decimal import Decimal as D, localcontext

SCALE = D("173.7178")
PI = D("3.1415926535897932384626433832795028841971693993751058209749445923078164")
BASE = (D(1500), D(350), D(".06"))


def illinois(origin, total, change):
    def derivative(x):
        exp_x = x.exp()
        combined = total + exp_x
        return exp_x * (change - combined) / (2 * combined ** 2) - 4 * (x - origin)

    first = origin
    if change > total:
        second = (change - total).ln()
    else:
        second = first - D(".5")
        while derivative(second) < 0:
            second -= D(".5")
    left = derivative(first)
    right = derivative(second)
    for _ in range(192):
        if abs(first - second) <= D("1e-50"):
            return (first / 2).exp()
        mid = first + (first - second) * left / (right - left)
        middle = derivative(mid)
        if middle * right <= 0:
            first = second
            left = right
        else:
            left /= 2
        second, right = mid, middle
    raise ArithmeticError("oracle did not converge")


def witness(initial, opponents):
    points, deviation, sigma = initial
    prior = (deviation / SCALE) ** 2
    information = D(0)
    residual = D(0)
    for opponent, uncertainty, score in opponents:
        g = D(1) / (1 + 3 * (uncertainty / SCALE) ** 2 / (PI * PI)).sqrt()
        p = 1 / (1 + (-g * (points - opponent) / SCALE).exp())
        information += g ** 2 * p * (1 - p)
        residual += g * (score - p)
    variance = 1 / information
    delta = residual * variance
    volatility = illinois((sigma * sigma).ln(), prior + variance, delta ** 2)
    posterior = 1 / (1 / (prior + volatility ** 2) + information)
    return points + posterior * residual * SCALE, SCALE * posterior.sqrt(), volatility


def compare(board, self, other):
    initial = board.get(self["uid"], BASE)
    opponent = board.get(other["uid"], BASE)
    result = D(int(self["hp"] > other["hp"]))
    if self["hp"] == other["hp"]:
        result = D("0.5")
    expected = witness(initial, [(opponent[0], opponent[1], result)])
    actual = (self["points"], self["deviation"], self["volatility"])
    errors = [abs(a - float(b)) for a, b in zip(actual, expected, strict=True)]
    if max(errors) > 1e-9 or errors[-1] > 1e-12:
        raise ArithmeticError("rating differs from 70-digit oracle")
    return expected, max(errors)


def verify_series(games):
    with localcontext() as ctx:
        ctx.prec = 70
        official = witness((D(1500), D(200), D(".06")), [(1400, 30, 1), (1550, 100, 0), (1700, 300, 0)])
        if abs(official[0] - D("1464.050670539089251")) > D("1e-15"):
            raise ArithmeticError("reference period failed")
        board = {}
        maximum = 0.
        for row in games:
            a, b = row["players"]
            left, delta_a = compare(board, a, b)
            right, delta_b = compare(board, b, a)
            board[a["uid"]] = left
            board[b["uid"]] = right
            maximum = max(maximum, delta_a, delta_b)
        return maximum
