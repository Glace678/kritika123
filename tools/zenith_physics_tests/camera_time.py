# 【模块职责】在独立整数算术中检验最小镜头时长的舍入方向、精确等号和闭区间不可行边界。
# 【上游入口与下游输出】新建外部测试库，读取生产函数结果，为每组合法参数检验当前值及前一个可表示值。
# 【线程模型与不变量】逐个种子构造近边界上界，不使用平台三次根作为判定依据。
# 【安全修改指南（供人类与轻量 AI 阅读）】上下界不可用容差替代；报告发现的向下舍入反例数量。
from collections import Counter
import ctypes as ct
from fractions import Fraction
import hashlib
import math
import random
import struct

from verify import FLAGS, ROOT, STRICT, TESTS, invoke, sha


def fitting(seconds, jerk):
    return 1799 * Fraction(seconds) ** 3 >= 10 * Fraction(jerk)


def adjacent(value):
    return math.nextafter(value, -math.inf), value, math.nextafter(value, math.inf)


def trials():
    bounds = (0., 1.e-7, 1.799e-7, 179.9, 179900., 310867200.)
    for duration in (.001, .25, 1., 10., 120.):
        for request in adjacent(duration):
            for bound in bounds:
                for limit in adjacent(bound):
                    yield request, limit
    for bad in (-math.inf, -1., 0., math.ulp(0.), math.inf, math.nan, float.fromhex("0x1.fffffffffffffp1023")):
        yield bad, 1.
        yield .001, bad
    for seed in range(1, 10001):
        rng = random.Random(seed)
        seconds = 2. ** rng.uniform(math.log2(.001), math.log2(120.))
        limit = float(Fraction(1799, 10) * Fraction(seconds) ** 3)
        yield .001, math.nextafter(limit, -math.inf)
        yield seconds, limit
        yield .001, math.nextafter(limit, math.inf)
        yield rng.uniform(.001, 120.), rng.uniform(0., 310867201.)


def decision(request, jerk, actual, stats):
    allowed = .001 <= request <= 120. and 0. <= jerk <= 310867200.
    if not allowed:
        stats["rejected"] += 1
        return actual == -1.
    stats["accepted"] += 1
    if not request <= actual <= 120. or not fitting(actual, jerk):
        return False
    if actual == request:
        stats["unchanged"] += 1
    else:
        stats["lengthened"] += 1
        if fitting(math.nextafter(actual, -math.inf), jerk):
            return False
    if 1799 * Fraction(actual) ** 3 == 10 * Fraction(jerk):
        stats["equal"] += 1
    baseline = max(request, math.cbrt(jerk / 179.9))
    if not fitting(baseline, jerk):
        stats["host_libm_too_short"] += 1
    return True


def run(output):
    helper = output / "shot_duration.so"
    command = [
        "g++", *FLAGS, *STRICT, "-shared", "-fPIC", "-I", ROOT,
        TESTS / "camera_time.cpp", "-o", helper,
    ]
    invoke(output, command, "camera-time")
    function = ct.CDLL(str(helper)).checked_seconds
    function.argtypes = [ct.c_double, ct.c_double]
    function.restype = ct.c_double
    trace = hashlib.sha256()
    stats = Counter(trials=0, disagreement=0)
    for request, jerk in trials():
        actual = function(request, jerk)
        stats["trials"] += 1
        if not decision(request, jerk, actual, stats):
            stats["disagreement"] += 1
        trace.update(struct.pack("<3d", request, jerk, actual))
    return dict(stats=stats, states=trace.hexdigest(), library=sha(helper), random_seeds=10000)
