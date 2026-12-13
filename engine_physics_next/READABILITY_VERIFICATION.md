# Client native physics readability verification

Scope: `engine_physics_next` plus the data-only C++ SB4 hot index and particle fill
meter. The same project Tree-sitter gate scanned all 21 source files with zero
violations (including function length, nesting and line width). Both C ABI
headers keep one declaration source and balanced linkage blocks in both
preprocessor branches. A C11 compiler parsed both public headers directly;
neither C ABI nor visibility was hidden from the gate.

## Linux verification

- GCC 14.2.0, `-O3 -std=c++20 -Wall -Wextra -Werror -ffp-contract=off`:
  `make all ultra` succeeded before and after. The old scalar/16-lane snapshot
  comparison still passes at 300 ticks; the ultra wall check passed 1,000/1,000
  and all 17 deterministic coupled-simulation counters agreed at 1,000 ticks.
- `nm -D --defined-only`: symbol name and kind lists match for both shared libraries,
  also against independently rebuilt pinned client commit `4b4a919`.
- Compared complete snapshot hashes at every 50th tick, with legacy SIMD and
  scalar (seed 7, 300 ticks each) and ultra (seed 6326, 1,000 ticks; seed 1273, 300
  ticks). All 38 checkpoint hashes, exact output sizes and all deterministic
  counters agreed with both the pre-cleanup build and the independently rebuilt
  `4b4a919` baseline; per-step timing was not treated as physics state.
- `ultra_benchmark.py --steps 1000`: both twins have all 100 expected hashes
  and match baseline hash and counter sequences. Final SHA-256:
  `c0a1e002c9d9918599859d01d3e38f4cc4aa551bbee49fd1a00f1b43387ee8ff`.
  The same existing timing assertions were kept. The before run exited 1 on
  the shared-host timing budget, and the after run exited 0; this is not a claimed
  compiler speedup.
- OpenJDK 21.0.13.1: the real `NativePhysicsBridge` entry point compiled with
  preview and ran against before/after builds of the `kpu_` library.
  Both reported 1,000 ticks,
  20 fragments, 5,081 emissions and valid=true. Both passed existing FFM read,
  metric, call-overhead and lifetime assertions.
- The C++ hot index returned the same ordered byte offsets for a two-model
  FE126/SB4 fixture containing Korean and Chinese names, matching the Python
  SB4 oracle; both native versions rejected a one-byte truncation with exit 2.
- The C++ particle meter, on a seeded synthetic 10,666-point frame, produced
  bit-identical 1920×1080 RGB output and identical JSON, retaining both reduction
  assertions. This is a CPU fill-model check, not GPU or in-game performance.

No Windows native build or real-machine claim is made by these checks.
