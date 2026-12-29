"""【模块职责】经真实 JAR 的公开教学终端跑一次有界对局，校验可躲、可挡、可打断和原表只观察。
【上下游】输入用户已核验的 NPC 派生索引与类路径；输出虚拟拍、实钟采样和独立断言。
【不变量】一 JVM／一个本机管道；不使用游戏账号、原版进程、键盘监视或外部网络。
【修改指南】对精确 HP 前后值、预警时序和多人占槽做直接断言，不把教学胜负外推给原版。
"""

import argparse
from itertools import chain
import json
from pathlib import Path
import subprocess
from time import monotonic

MAIN = "org.jfzr.feature.dojo.SparringConsole"


CASES = {
    "low": [
        "open 10 authored-practice",
        "spawn Goblin front 1.24 0 0",
        "walk 0 .4",
        "step 12",
        "state",
        "walk 0 0",
        "step 15",
        "state",
    ],
    "mid": [
        "open 40 authored-practice",
        "spawn GoblinThrower rear 1.1 0 0",
        "walk 0 .7",
        "step 7",
        "state",
        "walk 0 -4",
        "step 11",
        "state",
    ],
    "boss_dodge": [
        "open 70 authored-practice",
        "spawn GoblinInfantry front 1.2 0 0",
        "step 5",
        "dodge right",
        "state",
        "step 5",
        "state",
        "step 1",
        "state",
    ],
    "boss_guard": [
        "open 70 authored-practice",
        "spawn GoblinInfantry front 1.2 0 0",
        "guard on",
        "step 10",
        "state",
    ],
    "boss_counter": [
        "open 70 authored-practice",
        "spawn GoblinInfantry front 1.2 0 0",
        "step 2",
        "counter 1",
        "step 10",
        "state",
    ],
    "occlusion": [
        "open 70 authored-practice",
        "spawn GoblinThrower rear 4 0 0",
        "step 2",
        "wall on",
        "step 8",
        "state",
    ],
    "height": [
        "open 70 authored-practice",
        "start 0 4 0",
        "spawn Goblin front 1 0 0",
        "step 30",
        "state",
    ],
    "stock": ["open 70 stock-observe", "spawn GoblinInfantry front 1.2 0 0", "step 20", "state"],
    "habits": [
        "open 70 authored-practice",
        *(["dodge right", "step 12"] * 6),
        "spawn GoblinInfantry front 5.5 0 0",
        "step 2",
        "state",
    ],
    "crowd": ["open 70 stock-observe", *(["spawn GoblinThrower rear 1.05 0 0"] * 9), "step 95", "state"],
    "real": ["open 40 stock-observe", "spawn GoblinInfantry front 1.2 0 0", "run 20", "state"],
}


def run(args):
    chosen = CASES
    script = list(chain.from_iterable(chosen.values()))
    proc = subprocess.run(
        [str(args.java), "-cp", args.classpath, MAIN, str(args.index), args.index_sha256],
        input="\n".join([*script, "quit"]) + "\n",
        text=True,
        capture_output=True,
        check=True,
        timeout=12,
    )
    output = [json.loads(s) for s in proc.stdout.splitlines()]
    if len(script) != len(output):
        raise ValueError("missing live Java receipt")
    it = iter(output)
    results = {}
    for key, commands in chosen.items():
        lines = []
        for cmd in commands:
            reply = next(it)
            if not reply["ok"]:
                raise ValueError(cmd + ": " + reply["error"])
            lines.append((cmd, reply["value"]))
        results[key] = lines
    return results


def states(sequence):
    return [x for cmd, x in sequence if cmd == "state"]


def event(state, kind, why=None):
    selected = [e for e in state["events"] if e["kind"] == kind and (why is None or e["why"] == why)]
    if not selected:
        raise AssertionError((kind, why, [e["why"] for e in state["events"]]))
    return selected[0]


def test_low_mid(rows):
    early, late = states(rows["low"])
    tele = event(early, "telegraph")
    hit = event(late, "resolve", "authored_hit")
    delay = (tele["begin"] - early["npcs"][0]["first_seen_tick"]) * 50
    assert 450 < delay <= 700 and tele["aim"] == tele["player_at"]
    assert hit["tick"] == hit["due"] and hit["hp_before"] == 100 and hit["hp_after"] == 91
    assert late["practice_stun_until"] > late["tick"] and hit["player_at"] != tele["player_at"]
    mid, miss = states(rows["mid"])
    w = event(mid, "telegraph")
    m = event(miss, "resolve", "left_marked_area")
    mid_delay = (w["begin"] - mid["npcs"][0]["first_seen_tick"]) * 50
    assert 220 <= mid_delay <= 350 and mid["npcs"][0]["position"][0] > 1.1
    assert w["aim"][2] > w["player_at"][2] and m["aim"] == w["aim"] and m["hp_after"] == 100
    return {
        "low_reaction_ms": delay,
        "low_predicts": False,
        "hit_hp": [100, 91],
        "mid_reaction_ms": mid_delay,
        "mid_ranged_x": mid["npcs"][0]["position"][0],
        "mid_lead_z": w["aim"][2] - w["player_at"][2],
        "marked_aim_frozen": True,
    }


def test_boss(rows):
    pending, dodged, finished = states(rows["boss_dodge"])
    assert pending["completed_dodge_samples"] == 0 and dodged["completed_dodge_samples"] == 0
    assert finished["completed_dodge_samples"] == 1 and event(dodged, "resolve", "dodge")["hp_after"] == 100
    guarded = states(rows["boss_guard"])[0]
    assert event(guarded, "resolve", "guard")["hp_after"] == 100
    countered = states(rows["boss_counter"])[0]
    c = event(countered, "counter", "authored_guard_break")
    assert [c["hp_before"], c["hp_after"]] == [60, 53] and c["npc_stagger_until"] > c["tick"]
    habit = states(rows["habits"])[0]
    h = event(habit, "telegraph")
    bias = h["aim"][0] - h["player_at"][0]
    assert habit["completed_dodge_samples"] == 6 and abs(bias - 0.38) < 1e-9 and h["due"] - h["begin"] == 8
    return {
        "dodge_counted_only_after_completion": True,
        "guard_hp": 100,
        "counter_npc_hp": [60, 53],
        "boss_observation_reaction_ms": 50,
        "boss_telegraph_ms": 400,
        "six_completed_dodge_x_bias": round(bias, 3),
    }


def test_space(rows):
    hidden = states(rows["occlusion"])[0]
    assert event(hidden, "resolve", "occluded")["hp_after"] == 100
    height = states(rows["height"])[0]
    assert height["events"] == [] and height["npcs"][0]["position"][1] == 0
    stock = states(rows["stock"])[0]
    assert event(stock, "resolve", "unverified_stock_window_no_damage")["hp_after"] == 100
    crowded = states(rows["crowd"])[0]
    warned = sorted({e["serial"] for e in crowded["events"] if e["kind"] == "telegraph"})
    assert crowded["peak_attack_tokens"] == 4 and crowded["minimum_surface_gap"] >= -1e-7 and len(warned) == 9
    assert crowded["practice_player_hp"] == 100
    for e in crowded["events"]:
        if e["kind"] == "resolve":
            assert e["tick"] == e["due"] and e["due"] > e["begin"]
    return {
        "wall_blocked": True,
        "height_miss": True,
        "stock_observation_hp": 100,
        "max_active_tokens": 4,
        "nine_npcs_all_granted": warned,
        "minimum_horizontal_surface_gap": crowded["minimum_surface_gap"],
    }


def main():
    ap = argparse.ArgumentParser()
    for n in ("java", "index", "output"):
        ap.add_argument("--" + n, type=Path, required=True)
    for n in ("index-sha256", "classpath"):
        ap.add_argument("--" + n, required=True)
    args = ap.parse_args()
    start = monotonic()
    data = run(args)
    out = {
        "scope": "actual Java laboratory; not original attack windows, stage packets or devices",
        "index_sha256": args.index_sha256,
        **test_low_mid(data),
        **test_boss(data),
        **test_space(data),
    }
    clock = next(v for k, v in data["real"] if k == "run 20")
    assert (
        clock["advanced"] == 20
        and clock["clock"] == "monotonic_actual"
        and clock["elapsed_ns"] >= 1_000_000_000
    )
    out.update(
        real_clock=clock,
        verified_original_windows=0,
        scenarios=len(data),
        wall_seconds=round(monotonic() - start, 3),
    )
    with args.output.open("x", encoding="utf8") as file:
        file.write(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out))


def superseded_owner_report(page, origin):
    endpoint = origin + "/zenith/sparring/owner-perf"
    page.locator("#level").select_option("10")
    page.locator("#mode").select_option("stock-observe")
    page.locator("#begin").click()
    page.locator('#arena[data-level="10"]').wait_for()
    command = page.locator("#perf-command")
    command.fill("/perf report")
    def submit():
        page.locator("#perf-form").evaluate("(form) => form.requestSubmit()")
    with page.expect_response(endpoint) as first:
        submit()
    assert first.value.ok
    page.wait_for_function("document.querySelector('#perf-json').textContent.length > 0")
    prior = page.locator("#perf-json").text_content()
    page.locator("#level").select_option("40")
    page.evaluate("""() => {
      const native = window.fetch;
      window.ownerReports = { requests: [], restore: () => { window.fetch = native; } };
      window.fetch = (url, options) => {
        if (String(url) === 'owner-perf') ownerReports.requests.push({signal: options.signal, at: performance.now()});
        return native(url, options);
      };
    }""")
    held = []
    def hold(route):
        if not held:
            held.append(route)
        else:
            route.continue_()
    page.route(endpoint, hold)
    try:
        submit()
        limit = monotonic() + 0.4
        while not held and monotonic() < limit:
            page.wait_for_timeout(10)
        assert held, "old owner report did not reach the ordinary local request"
        witness = page.evaluate("""() => {
          const old = ownerReports.requests[0], valid = performance.now() - old.at < 500;
          document.querySelector('#begin').click();
          return { valid, canceled: old.signal.aborted };
        }""")
        assert witness["valid"], "owner report timeout reached before ordinary switch witness"
        page.locator('#arena[data-level="40"]').wait_for()
        frozen = page.locator("#perf-json").text_content() == prior
        with page.expect_response(endpoint) as current:
            submit()
        assert current.value.ok
        expected = current.value.json()
        page.wait_for_function("""expected => {
          const content = document.querySelector('#perf-json').textContent;
          return JSON.stringify(JSON.parse(content).authoritative_owner) === JSON.stringify(expected);
        }""", arg=expected)
        return dict(old_owner_report_canceled=witness["canceled"], previous_export_preserved=frozen,
                    fresh_owner_report_matches=True)
    finally:
        if held and not held[0].request.failure:
            held[0].abort("failed")
        page.unroute(endpoint, hold)
        page.evaluate("ownerReports.restore(); delete window.ownerReports")


if __name__ == "__main__":
    main()
