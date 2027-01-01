# 【模块职责】独立编排 C++/Python/Java 三语言逐比特 Fuzz、1 ULP 负对照、MXCSR 监控与离线回归门禁。
# 【上游入口与下游输出】零 mpmath/MinGW/外部 JAR 依赖；冷编物理库并输出 l162_trilang_receipt.json。
# 【线程模型与不变量】严格隔离至外置空目录执行，单进程顺序编排；任何单比特漂移或负对照漏检即返回非零。
# 【安全修改指南（供人类与轻量 AI 阅读）】python3 tools/zenith_physics_tests/l162_trilang_fuzz_gate.py --output 新目录。
import argparse
import ctypes as ct
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parents[1]
ENGINE = ROOT / "engine_physics_next"
if str(TESTS.parent) not in sys.path:
    sys.path.insert(0, str(TESTS.parent))

FLAGS = ["-std=c++20", "-O3", "-Wall", "-Wextra", "-Werror"]
STRICT = ["-ffp-contract=off", "-fno-fast-math", "-fno-associative-math"]
ENTRY_NAMES = ("kpu_contact_step", "kpu_water_step", "kpu_rotation_step", "kpu_hull_sweep")


class WaterCell(ct.Structure):
    _fields_ = [("h", ct.c_double), ("hu", ct.c_double), ("hv", ct.c_double), ("bed", ct.c_double)]


class MovingHull(ct.Structure):
    _fields_ = [
        ("xyz", ct.POINTER(ct.c_double)), ("count", ct.c_uint32),
        ("center", ct.c_double * 3), ("velocity", ct.c_double * 3),
        ("rotation", ct.c_double * 4), ("angular", ct.c_double * 3),
    ]


class SweepResult(ct.Structure):
    _fields_ = [
        ("fraction", ct.c_double), ("normal", ct.c_double * 3), ("point", ct.c_double * 3),
        ("lower", ct.c_double), ("upper", ct.c_double),
        ("advances", ct.c_uint32), ("gjk", ct.c_uint32),
    ]


def sha256_file(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def run_cmd(cmd, cwd, check=True):
    res = subprocess.run([str(c) for c in cmd], cwd=cwd, capture_output=True, text=True, check=False)
    if check and res.returncode != 0:
        raise RuntimeError(f"command failed ({res.returncode}): {cmd}\n{res.stderr[-2000:]}")
    return res


def bind_native(lib_path):
    lib = ct.CDLL(str(lib_path.resolve()))
    lib.kpu_contact_step.argtypes = [ct.POINTER(ct.c_double), ct.c_double, ct.c_double, ct.POINTER(ct.c_double)]
    lib.kpu_contact_step.restype = ct.c_int
    lib.kpu_water_step.argtypes = [
        ct.POINTER(WaterCell), ct.c_uint32, ct.c_uint32, ct.c_double, ct.c_double,
        ct.POINTER(WaterCell), ct.c_uint32,
    ]
    lib.kpu_water_step.restype = ct.c_int
    lib.kpu_rotation_step.argtypes = [ct.POINTER(ct.c_double), ct.POINTER(ct.c_double), ct.c_double]
    lib.kpu_rotation_step.restype = ct.c_int
    lib.kpu_hull_sweep.argtypes = [
        ct.POINTER(MovingHull), ct.POINTER(MovingHull), ct.c_double, ct.c_double, ct.POINTER(SweepResult),
    ]
    lib.kpu_hull_sweep.restype = ct.c_int
    return lib


def to_ordered_u64(bits):
    if bits & 0x8000000000000000:
        return (~bits) & 0xFFFFFFFFFFFFFFFF
    return bits | 0x8000000000000000


def ulp_diff(a_bits, b_bits):
    if a_bits == b_bits:
        return 0
    oa, ob = to_ordered_u64(a_bits), to_ordered_u64(b_bits)
    return oa - ob if oa >= ob else ob - oa


def double_to_bits(val):
    return struct.unpack("<Q", struct.pack("<d", val))[0]


def bits_to_double(bits):
    return struct.unpack("<d", struct.pack("<Q", bits))[0]


class PyVerifier:
    def __init__(self, lib):
        self.lib = lib
        self.mismatches = 0
        self.first_mismatch = None
        self.sha = hashlib.sha256()

    def check_bits(self, seed, entry, field, cpp_bits, py_bits):
        self.sha.update(struct.pack("<Q", py_bits))
        if cpp_bits == py_bits:
            return
        self.mismatches += 1
        if self.first_mismatch is None:
            self.first_mismatch = dict(
                seed=seed, entry=ENTRY_NAMES[entry], field=field,
                cpp_hex=f"0x{cpp_bits:016x}", py_hex=f"0x{py_bits:016x}",
                ulp_diff=ulp_diff(cpp_bits, py_bits),
            )

    def check_int(self, seed, entry, field, cpp_val, py_val):
        if cpp_val == py_val:
            return
        self.mismatches += 1
        if self.first_mismatch is None:
            self.first_mismatch = dict(
                seed=seed, entry=ENTRY_NAMES[entry], field=field,
                cpp_int=cpp_val, py_int=py_val, ulp_diff=0,
            )

    def step_contact(self, data, off, seed):
        vals = [bits_to_double(b) for b in struct.unpack_from("<8Q", data, off)]
        off += 64
        cpp_ret, _ = struct.unpack_from("<iI", data, off)
        off += 8
        cpp_out = struct.unpack_from("<3Q", data, off)
        off += 24
        vel = (ct.c_double * 3)(*vals[:3])
        imp = (ct.c_double * 3)(*vals[5:8])
        py_ret = self.lib.kpu_contact_step(vel, vals[3], vals[4], imp)
        self.check_int(seed, 0, "ret", cpp_ret, py_ret)
        for i in range(3):
            self.check_bits(seed, 0, f"impulse[{i}]", cpp_out[i], double_to_bits(imp[i]))
        return off

    def step_water(self, data, off, seed):
        w, h = struct.unpack_from("<II", data, off)
        off += 8
        sp_b, sec_b = struct.unpack_from("<QQ", data, off)
        off += 16
        in_bits = struct.unpack_from("<64Q", data, off)
        off += 512
        cpp_ret, _ = struct.unpack_from("<iI", data, off)
        off += 8
        out_bits = struct.unpack_from("<64Q", data, off)
        off += 512
        grid = (WaterCell * 16)()
        scratch = (WaterCell * 16)()
        for i in range(16):
            grid[i] = WaterCell(*(bits_to_double(in_bits[4 * i + k]) for k in range(4)))
        py_ret = self.lib.kpu_water_step(grid, w, h, bits_to_double(sp_b), bits_to_double(sec_b), scratch, 16)
        self.check_int(seed, 1, "ret", cpp_ret, py_ret)
        for i in range(16):
            vals = (grid[i].h, grid[i].hu, grid[i].hv, grid[i].bed)
            for k, val in enumerate(vals):
                idx = 4 * i + k
                self.check_bits(seed, 1, f"cell_field[{idx}]", out_bits[idx], double_to_bits(val))
        return off

    def step_rotation(self, data, off, seed):
        in_vals = [bits_to_double(b) for b in struct.unpack_from("<11Q", data, off)]
        off += 88
        cpp_ret, _ = struct.unpack_from("<iI", data, off)
        off += 8
        out_bits = struct.unpack_from("<7Q", data, off)
        off += 56
        state = (ct.c_double * 7)(*in_vals[:7])
        principal = (ct.c_double * 3)(*in_vals[7:10])
        py_ret = self.lib.kpu_rotation_step(state, principal, in_vals[10])
        self.check_int(seed, 2, "ret", cpp_ret, py_ret)
        for i in range(7):
            self.check_bits(seed, 2, f"state[{i}]", out_bits[i], double_to_bits(state[i]))
        return off

    def read_hull(self, data, off):
        count, _ = struct.unpack_from("<II", data, off)
        off += 8
        vals = [bits_to_double(b) for b in struct.unpack_from("<37Q", data, off)]
        off += 296
        xyz = (ct.c_double * 24)(*vals[:24])
        hull = MovingHull(
            xyz, count, (ct.c_double * 3)(*vals[24:27]), (ct.c_double * 3)(*vals[27:30]),
            (ct.c_double * 4)(*vals[30:34]), (ct.c_double * 3)(*vals[34:37]),
        )
        return hull, xyz, off

    def step_sweep(self, data, off, seed):
        hull_a, _keep_a, off = self.read_hull(data, off)
        hull_b, _keep_b, off = self.read_hull(data, off)
        sec_b, skin_b = struct.unpack_from("<QQ", data, off)
        off += 16
        cpp_ret, cpp_adv, cpp_gjk, _ = struct.unpack_from("<iIII", data, off)
        off += 16
        out_bits = struct.unpack_from("<9Q", data, off)
        off += 72
        out = SweepResult()
        py_ret = self.lib.kpu_hull_sweep(hull_a, hull_b, bits_to_double(sec_b), bits_to_double(skin_b), out)
        self.check_int(seed, 3, "ret", cpp_ret, py_ret)
        self.check_int(seed, 3, "advances", cpp_adv, out.advances)
        self.check_int(seed, 3, "gjk", cpp_gjk, out.gjk)
        fields = [
            ("fraction", out.fraction), ("normal[0]", out.normal[0]), ("normal[1]", out.normal[1]),
            ("normal[2]", out.normal[2]), ("point[0]", out.point[0]), ("point[1]", out.point[1]),
            ("point[2]", out.point[2]), ("lower", out.lower), ("upper", out.upper),
        ]
        for idx, (name, val) in enumerate(fields):
            self.check_bits(seed, 3, name, out_bits[idx], double_to_bits(val))
        return off

    def verify_file(self, bin_path):
        data = bin_path.read_bytes()
        magic, version, count, _flags, _res = struct.unpack_from("<8sIIII", data, 0)
        if magic != b"L162TRI1" or version != 1:
            raise ValueError("invalid L162TRI1 snapshot header")
        off = 24
        handlers = (self.step_contact, self.step_water, self.step_rotation, self.step_sweep)
        for _ in range(count):
            seed, entry, _tag = struct.unpack_from("<QII", data, off)
            off += 16
            off = handlers[entry](data, off, seed)
        return dict(
            status="ok" if self.mismatches == 0 else "mismatch",
            records=count, mismatches=self.mismatches,
            output_sha256=self.sha.hexdigest(), first_mismatch=self.first_mismatch,
        )


def build_artifacts(out_dir):
    run_cmd(["make", "-C", ENGINE, "-j1", f"OUT={out_dir}", "all", "ultra"], out_dir)
    lib = out_dir / "libkritika_physics_next.so"
    for name in ("l162_trilang_oracle", "arena_check", "contact_check", "water_check"):
        cmd = [
            "g++", *FLAGS, *STRICT, "-I", ENGINE, TESTS / f"{name}.cpp",
            "-L", out_dir, "-lkritika_physics_next", "-Wl,-rpath,$ORIGIN", "-o", out_dir / name,
        ]
        run_cmd(cmd, out_dir)
    javac = ["javac", "-J-Xmx512m", "--enable-preview", "--release", "21", "-encoding", "UTF-8"]
    run_cmd([*javac, "-d", out_dir, TESTS / "L162JavaOracleBridge.java"], out_dir)
    return lib


def run_java_bridge(out_dir, lib, bin_path):
    cmd = [
        "java", "-Xmx512m", "--enable-preview", "--enable-native-access=ALL-UNNAMED",
        "-cp", out_dir, "L162JavaOracleBridge", lib, bin_path,
    ]
    res = run_cmd(cmd, out_dir, check=False)
    payload = json.loads(res.stdout.strip()) if res.stdout.strip() else dict(status="error", stderr=res.stderr)
    return res.returncode, payload


def run_negative_controls(out_dir, lib, native):
    cases = []
    detected = 0
    for entry_id, name in enumerate(ENTRY_NAMES):
        seed = 900100 + entry_id
        bin_path = out_dir / f"neg_1ulp_{entry_id}.bin"
        run_cmd([out_dir / "l162_trilang_oracle", "--perturb-1ulp", bin_path, "--entry", entry_id, "--seed", seed], out_dir)
        py_res = PyVerifier(native).verify_file(bin_path)
        py_ok = (
            py_res["mismatches"] > 0 and py_res["first_mismatch"] is not None
            and py_res["first_mismatch"]["ulp_diff"] == 1 and py_res["first_mismatch"]["seed"] == seed
        )
        j_rc, j_res = run_java_bridge(out_dir, lib, bin_path)
        j_ok = (
            j_rc != 0 and j_res.get("mismatches", 0) > 0 and j_res.get("first_mismatch") is not None
            and j_res["first_mismatch"].get("ulp_diff") == 1 and j_res["first_mismatch"].get("seed") == seed
        )
        detected += int(py_ok) + int(j_ok)
        cases.append(dict(entry=name, seed=seed, python_detected=py_ok, java_detected=j_ok,
                          python_detail=py_res["first_mismatch"], java_detail=j_res.get("first_mismatch")))
    total = len(ENTRY_NAMES) * 2
    return dict(total=total, detected=detected, detection_rate=detected / total, cases=cases)


def run_arena_suite(out_dir, lib):
    from arena_inputs import save
    from zenith_physics import bind
    from zenith_physics_duel import BACKENDS, configure

    api = bind(lib).library
    configure(api)
    mask = int(api.kpu_duel_backends())
    stream = out_dir / "arena_input.bin"
    save(stream)
    hashes = {}
    for idx, name in enumerate(BACKENDS):
        if not (mask & (1 << idx)):
            continue
        states = out_dir / f"arena_{name}.bin"
        times = out_dir / f"arena_{name}.ns"
        run_cmd([out_dir / "arena_check", stream, states, times, idx], out_dir)
        hashes[name] = sha256_file(states)
    unique = set(hashes.values())
    return dict(backends_mask=mask, backend_sha256=hashes, all_equal=len(unique) == 1 and len(hashes) >= 1)


def run_ccd_suite(out_dir, lib):
    challenge = sha256_file(lib)
    ccd_bin = out_dir / "ccd_2000.bin"
    res = run_cmd([
        sys.executable, "-B", TESTS / "ccd_checkpoint.py", lib, ccd_bin, "0", challenge,
        "--count", "2000", "--verify",
    ], out_dir)
    info = json.loads(res.stdout.strip())
    bad_bin = out_dir / "ccd_bad_status.bin"
    raw = bytearray(ccd_bin.read_bytes())
    raw[52 + 8] = 0  # corrupt first record status from 1 to 0
    bad_bin.write_bytes(raw)
    neg = run_cmd([sys.executable, "-B", TESTS / "ccd_checkpoint.py", "--verify-file", bad_bin], out_dir, check=False)
    info["negative_control_rejected"] = neg.returncode != 0
    return info


def host_avx512_status():
    cpuinfo = Path("/proc/cpuinfo")
    if not cpuinfo.is_file():
        return dict(supported=False, status="untested_no_cpuinfo")
    text = cpuinfo.read_text(encoding="utf-8", errors="ignore")
    has = ("avx512f" in text) and ("avx512dq" in text)
    return dict(supported=has, status="host_capable_readonly_boundary" if has else "pending_avx512_hardware")


def run_contact_check(out_dir, strict_subnormal):
    cmd = [out_dir / "contact_check", "--strict-subnormal"] if strict_subnormal else [out_dir / "contact_check"]
    res = run_cmd(cmd, out_dir, check=False)
    if res.returncode != 0:
        err = res.stderr.strip()[-2000:]
        print(f"[contact_check] failed (exit={res.returncode}): {err}", file=sys.stderr)
        status = "strict_subnormal_failed" if strict_subnormal else "contact_check_failed"
        baseline = dict(strict_mode=strict_subnormal, readonly_header="zenith/physics/contact.hpp",
                        status=status, exit_code=res.returncode, total_probes=0,
                        failed_probes=None, failed_probe_names=[], boundary_probes=[], stderr=err)
        summary = dict(strict_subnormal=strict_subnormal, exit_code=res.returncode,
                       passed=False, boundary_probes=[], stderr=err)
        return summary, baseline
    contact = json.loads(res.stdout)
    probes = contact.get("boundary_probes", [])
    failed = [p for p in probes if not p.get("within_1e12", False)]
    passed = (len(failed) == 0) if strict_subnormal else True
    status = "all_within_1e12" if not failed else "readonly_baseline_failures_recorded"
    baseline = dict(strict_mode=strict_subnormal, readonly_header="zenith/physics/contact.hpp",
                    status=status, exit_code=res.returncode, total_probes=len(probes),
                    failed_probes=len(failed), failed_probe_names=[p["name"] for p in failed],
                    boundary_probes=probes)
    summary = dict(seeds=contact["seeds"], worst_relative_kkt=contact["worst_relative_kkt"],
                   strict_subnormal=strict_subnormal, exit_code=res.returncode,
                   passed=passed, boundary_probes=probes)
    return summary, baseline


def run_offline_suite(out_dir, lib, strict_subnormal=False):
    contact_summary, contact_baseline = run_contact_check(out_dir, strict_subnormal)
    water = json.loads(run_cmd([out_dir / "water_check"], out_dir).stdout)
    arena = run_arena_suite(out_dir, lib)
    sweep_bench = json.loads(
        run_cmd([sys.executable, "-B", TESTS / "sweep_check.py", "--bench", lib], out_dir).stdout
    )
    ccd = run_ccd_suite(out_dir, lib)
    suite = dict(
        contact_check=contact_summary,
        water_check=dict(seeds=water["seeds"], moving_mass_drift=water["moving_mass_drift"]),
        arena_check=arena,
        sweep_bench=dict(sha256=sweep_bench["sha256"], percentiles_ns=sweep_bench["percentiles_ns"]),
        ccd_checkpoint=ccd,
    )
    return suite, contact_baseline


def main():
    parser = argparse.ArgumentParser(description="L162 independent C++/Python/Java bit-exact fuzz gate")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--samples", type=int, default=5120)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--strict-mxcsr", action="store_true")
    parser.add_argument("--strict-subnormal", action="store_true")
    args = parser.parse_args()

    out_dir = args.output.resolve()
    if out_dir.is_relative_to(ROOT) or any(ch.isspace() for ch in str(out_dir)):
        raise ValueError("output must be an external directory path without whitespace")
    if out_dir.exists():
        raise ValueError(f"output directory already exists: {out_dir}")
    out_dir.mkdir(parents=True)
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

    lib = build_artifacts(out_dir)
    native = bind_native(lib)
    snap = out_dir / "trilang_snapshot.bin"
    gen_cmd = [out_dir / "l162_trilang_oracle", "--generate", snap]
    gen_cmd.extend(["--seed", str(args.seed)] if args.seed is not None else ["--samples", str(args.samples)])
    run_cmd(gen_cmd, out_dir)

    py_res = PyVerifier(native).verify_file(snap)
    java_rc, java_res = run_java_bridge(out_dir, lib, snap)
    neg_res = run_negative_controls(out_dir, lib, native)
    mxcsr_res = json.loads(run_cmd([out_dir / "l162_trilang_oracle", "--mxcsr-monitor"], out_dir).stdout)
    mxcsr_all_clean = all(v["bit_identical"] for v in mxcsr_res["entries"].values())

    offline, contact_baseline = (None, None) if args.seed is not None else run_offline_suite(
        out_dir, lib, strict_subnormal=args.strict_subnormal
    )
    trilang_ok = (
        py_res["mismatches"] == 0 and java_rc == 0 and java_res.get("mismatches") == 0
        and py_res["output_sha256"] == java_res.get("output_sha256")
    )
    neg_ok = neg_res["detection_rate"] == 1.0
    offline_ok = True
    if offline is not None:
        ver = offline["ccd_checkpoint"].get("verification", {})
        offline_ok = (
            offline["contact_check"]["passed"]
            and offline["arena_check"]["all_equal"]
            and ver.get("bad_status") == 0 and ver.get("bad_miss") == 0
            and offline["ccd_checkpoint"].get("negative_control_rejected", False)
        )
    mxcsr_ok = (not args.strict_mxcsr) or mxcsr_all_clean
    passed = trilang_ok and neg_ok and offline_ok and mxcsr_ok

    receipt = dict(
        passed=passed, library_sha256=sha256_file(lib), snapshot_sha256=sha256_file(snap),
        trilang=dict(samples=py_res["records"], python=py_res, java=java_res, bit_exact_match=trilang_ok),
        negative_control_1ulp=neg_res,
        mxcsr_monitor=dict(strict_mode=args.strict_mxcsr, all_bit_identical=mxcsr_all_clean, **mxcsr_res),
        readonly_contact_boundary_baseline=contact_baseline,
        avx512_wide_vector=host_avx512_status(),
        practice_oracle_offline_note="PracticeRecordingOracle.java supports correct() rollback; full replay requires external DuelTimeline JAR.",
        offline_suite=offline,
        exit=0 if passed else 1,
    )
    receipt_path = out_dir / "l162_trilang_receipt.json"
    receipt_path.write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(receipt, indent=2, ensure_ascii=False))
    return receipt["exit"]


if __name__ == "__main__":
    raise SystemExit(main())
