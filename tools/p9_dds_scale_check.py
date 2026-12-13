"""Corpus-size regression only. These are generated mip chains, NOT a performance test of the installed game."""

from pathlib import Path
from tempfile import TemporaryDirectory
import argparse, hashlib, json, shutil, struct, time
from p9_texture_budget_auditor import compile_tree, restore, fixture, safe, sha_file

BIG, COUNT = 569, 43077


def exercise(folder, levels=1):
    if shutil.disk_usage(folder).free < 2_220_000_000:
        raise SystemExit("Choose an empty scratch area with at least 2.22 GB free.")
    tall = bytearray(fixture(1024, 800, b"DXT5"))
    small = bytearray(fixture(32, 32, b"DXT1"))
    rows = {}
    seen = set()
    start = time.monotonic()
    with TemporaryDirectory(dir=folder, prefix="p9-mip-scale-") as tmp:
        root = Path(tmp)
        built = root / "pack"
        check = root / "decoded"
        with TemporaryDirectory(dir=root, prefix="synthetic-") as source:
            source = Path(source)
            for index in range(COUNT):
                chunk = source / f"bucket_{index // 300:04d}"
                if not index % 300:
                    chunk.mkdir()
                dest = chunk / f"mip-test-{index:05d}.dds"
                payload = tall if index < BIG else small
                struct.pack_into("<I", payload, 128, index)
                struct.pack_into("<I", payload, len(payload) - 4, index)
                h = hashlib.sha256(payload).hexdigest()
                assert h not in seen
                seen.add(h)
                with dest.open("xb") as f:
                    f.write(payload)
                if index < BIG:
                    rows[dest.relative_to(source).as_posix()] = h
            t = time.monotonic()
            metrics = compile_tree(source, built, top=BIG, levels=levels)
            elapsed = time.monotonic() - t
            assert metrics["dds"] == COUNT and metrics["changed"] == BIG and metrics["eligible"] == BIG
            assert (
                metrics["selectedPayloadSaving"] > (0.74 if levels == 1 else 0.93) and len(seen) == COUNT
            )
            expected = 1 - 4 ** (-levels)
            assert metrics["minimumTopSurfaceSaving"] == expected
            # Independently compare the DXT5 header's size at each selected top level (not file length).
            for label in rows:
                with safe(source, label).open("rb") as f:
                    before = struct.unpack_from("<I", f.read(24), 20)[0]
                with safe(built / "overlays", label).open("rb") as f:
                    after = struct.unpack_from("<I", f.read(24), 20)[0]
                assert before == 819200 and before == after * 4**levels
            assert all(sha_file(safe(source, p)) == h for p, h in rows.items())
        # Keep independent hashes and release the generated input before reconstructing.
        t = time.monotonic()
        proof = restore(built, check)
        assert proof["restored"] == BIG
        for name, digest in rows.items():
            assert sha_file(safe(check, name)) == digest
        return dict(
            scope="Synthetic BC1/BC3 scale only; not original DDS, bandwidth, FPS or global coverage.",
            uniqueChains=len(seen),
            compileSeconds=round(elapsed, 3),
            restoreSeconds=round(time.monotonic() - t, 3),
            totalSecondsBeforeCleanup=round(time.monotonic() - start, 3),
            restoredIndependentSHA256=BIG,
            manifestSHA256=sha_file(built / "dds-ledger.json"),
            metrics=metrics,
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("scratch", type=Path)
    p.add_argument("--levels", type=int, default=1, choices=[1, 2])
    args = p.parse_args()
    print(json.dumps(exercise(args.scratch.resolve(strict=True), args.levels), indent=2))
