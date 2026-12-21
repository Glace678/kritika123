"""【职责】比较真实双 UDP 回环、受控缺答、独立十进制公式以及 C/JS 两个 RFC3550 实现。
【上下游】只用隔离端点与信号时间（无身份）；产生单份可复算摘要。
【不变量】故意不答不等于机器真的丢包；无法区分 TCP 重传时必须写 unknown。
【修改指南】得用序列差和独立参考，不得自证误差为零。
"""

import argparse, ctypes as C, hashlib, json, subprocess
from decimal import Decimal
from pathlib import Path
from common.p18_perf_net import exchange

ROOT = Path(__file__).resolve().parents[1]


def js_witness(v):
    module = (ROOT / "model_viewer_upgrade/p18_sparring/perf_meter.js").as_uri()
    constant = json.dumps(v)
    js = f"""
import {{Probes}} from {json.dumps(module)};
const a=new Probes(),transit={constant};
for(let i=0;i<transit.length;i++){{const send=i*50;a.accept(send-4,send,send,send+transit[i]);}}
process.stdout.write(JSON.stringify(a.data()));"""
    return json.loads(
        subprocess.check_output(["node", "--input-type=module", "-e", js], text=True)
    )


def main(a):
    clean = exchange(64)
    loss = exchange(64, (7, 23, 47))
    assert clean["replies"] == 64 and clean["missing_in_window"] == 0
    assert (
        loss["replies"] == 61
        and loss["last_window"] == 60
        and loss["missing_in_window"] == 3
    )
    f = C.CDLL(str(a.library.resolve())).p18_arrival_jitter
    f.restype = C.c_double
    f.argtypes = [C.c_double, C.c_double]
    values = [4, 8, 5, 19, 2, 13, 21, 8, 6, 15, 10, 27, 3, 11, 7, 20]
    j = Decimal(0)
    native = 0.0
    for one, two in zip(values, values[1:]):
        j += (abs(Decimal(two - one)) - j) / 16
        native = f(native, two - one)
    browser = js_witness(values)
    expected = float(j)
    assert (
        abs(native - expected) < 0.0001
        and abs(browser["interarrival_jitter_ms"] - expected) < 0.0001
    )
    err = []
    for m in (clean, loss):
        oracle = Decimal(0)
        for diff in m.pop("sequence_delta_ms"):
            oracle += (abs(Decimal(str(diff))) - oracle) / 16
        err.append(abs(m["interarrival_jitter_ms"] - float(oracle)))
    report = dict(
        udp_baseline=clean,
        udp_intentionally_unanswered=loss,
        who_omitted="controlled local receiver no reply for 7,23,47; not physical transport failure",
        exact_oracle=expected,
        native=native,
        js=browser["interarrival_jitter_ms"],
        maximum_real_sequence_formula_error_ms=max(err),
    )
    a.out.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--library", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    main(ap.parse_args())
