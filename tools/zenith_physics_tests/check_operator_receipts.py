# 【模块职责】以真实原生基准输出的副本做反例核验；不自行生成达标的数列。
# 【上游入口与下游输出】接收 verify.py 的本轮输出目录，核对原始证物、派生结果和严格拒绝路径。
# 【线程模型与不变量】所有反例仅在内存中改局部副本，不覆盖实测数据，不接触外部系统。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增检查必须对应有效的正例，并保持三种数值域及房间路径分离。

from copy import deepcopy
from hashlib import sha256
import math
import json
from pathlib import Path
import sys

from operator_receipts import contracts, read_numeric, require


def raw_data(directory):
    result = json.loads((directory / "receipt.json").read_bytes())
    require(result["sources_unchanged"] is True, "source tree drift")
    report = read_numeric(directory, result["numerics"])
    digest = result.get("operator_sha256")
    if digest is not None:
        raw = (directory / "operator_contracts.json").read_bytes()
        require(sha256(raw).hexdigest() == digest, "receipt digest mismatch")
        require(json.loads(raw) == report, "replayed operator report changed")
    rows = []
    for key in ("contact", "rotation", "water"):
        rows.append(json.loads((directory / (key + ".json")).read_bytes()))
    require(report["numeric_bridge_limits"], "input must be an actual positive run")
    return rows, report


def expect_rejection(rows, mutate):
    clone = deepcopy(rows)
    mutate(clone)
    try:
        contracts(*clone)
    except ValueError:
        return
    raise AssertionError("invalid measurement accepted")


def check_controls(rows):
    actions = (
        lambda data: data[0]["translation_distances_m"].pop(),
        lambda data: data[0].update(translation_lanes=0),
        lambda data: data[0].update(translation_ticks=239),
        lambda data: data[0].update(corner_warm=0),
        lambda data: data[0].update(corner_unresolved=1),
        lambda data: data[0]["corner_energy_J"].pop(),
        lambda data: data[0]["corner_energy_J"].__setitem__(320, 1.e14),
        lambda data: data[0]["bridge_distances_m"].pop(),
        lambda data: data[0]["bridge_distances_m"].__setitem__(1, float("nan")),
        lambda data: data[0].update(seeds=9999),
        lambda data: data[0]["solid_horizontal_distances_m"].pop(),
        lambda data: data[0]["solid_inclined_distances_m"].__setitem__(1, float("inf")),
        lambda data: data[0].update(solid_horizontal_distances_m=[1.] * 360, solid_horizontal_relative_error=0),
        lambda data: data[0].update(box_limit_distances_m=data[0]["bridge_distances_m"]),
        lambda data: data[1]["oracle"].update(dps=50),
        lambda data: data[1]["checkpoints"].pop(),
        lambda data: data[1]["checkpoints"][1]["state"].__setitem__(5, 15),
        lambda data: data[1]["rows"][1]["samples"][0].__setitem__(3, 0.25),
        lambda data: data[1].update(orders=[3., 4.]),
        lambda data: data[2]["lake"].update(steps=9999),
        lambda data: data[2]["nonbinary"].update(wrong_bed_flow=0),
        lambda data: data[2]["nonbinary"]["peak_each_100_steps"].pop(),
    )
    for action in actions:
        expect_rejection(rows, action)
    return len(actions)


def check_boundaries(rows):
    negative = deepcopy(rows)
    negative[2]["lake"]["min_h"] = -1.e-100
    require(not contracts(*negative)["numeric_bridge_limits"], "negative dry depth")
    equal = deepcopy(rows)
    equal[2]["lake"]["peak_each_100_steps"][-1] = 1.e-13
    equal[2]["lake"]["peak_flow"] = 1.e-13
    require(not contracts(*equal)["numeric_bridge_limits"], "strict velocity bound")
    angular = deepcopy(rows)
    angular[1]["max_world_momentum_drift"] = 1.e-12
    angular[1]["checkpoints"][-1]["max_drift"] = 1.e-12
    require(not contracts(*angular)["numeric_bridge_limits"], "strict angular bound")
    bad = deepcopy(rows)
    source = bad[0]
    readings = source["solid_inclined_distances_m"]
    readings[0] *= 1.00000001
    expected = math.fsum(readings) / len(readings)
    source["solid_inclined_relative_error"] = max(abs(d / expected - 1) for d in readings)
    require(not contracts(*bad)["solid_room_limits"], "early velocity quantization not caught")
    drift = deepcopy(rows)
    values = drift[0]["translation_distances_m"]
    values[0] *= 1.00000001
    mean = math.fsum(values) / len(values)
    drift[0]["translation_relative_error"] = max(abs(d / mean - 1) for d in values)
    require(not contracts(*drift)["translation_limits"], "translation drift not caught")
    return 5


def main(directory):
    rows, report = raw_data(directory)
    out = dict(malformed_rejected=check_controls(rows), thresholds_checked=check_boundaries(rows))
    out.update(bridge=report["numeric_bridge_limits"], both_paths=report["including_room_float"])
    out["translation_limits"] = report["translation_limits"]
    require(out["translation_limits"], "current translation measurement")
    out["solid_room_limits"] = report["solid_room_limits"]
    require(out["solid_room_limits"], "current solid room measurement")
    print(json.dumps(out, sort_keys=True))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
