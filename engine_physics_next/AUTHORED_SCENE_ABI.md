# Optional authored scene ABI (Linux x86-64)

Build from the native source directory with a GCC-compatible C++20 compiler and GNU-compatible
ELF linker. This was tested with Linux x86-64 GCC. This target is not part of default `make`,
`make all` or `make ultra` and does not alter either existing library, protocol or application.
Windows/MinGW and macOS are not supported by this target.

```sh
make authored_scene OUT=/path/to/private-output
python3 -B check_authored_scene.py /path/to/private-output/libkpu_authored_scene_v1.so
nm -D --defined-only /path/to/private-output/libkpu_authored_scene_v1.so
```

The last command must list only `kpu_authored_scene_v1`. The preprocessor scalar path and
compiler no-vectorization/strict FP flags apply only to this library. Reproducibility is
verified with the same compiler and source, not promised across compilers or architectures.
Keep the output in an owner-controlled directory. Consumers must approve the exact binary;
do not add it to an automatic loading path.

The C header specifies fixed-size caller-owned disjoint buffers. The scene has one immutable
oriented box and one root-local rig pose per call. The host owns both and supplies strictly
increasing positive simulation ticks; each control contains one sweep. Quaternions are WXYZ,
positions are metres, impulse is N·s, torque impulse is N·m·s, inverse inertia is (kg·m²)^−1.
Shard output is closed world-space geometry at fracture, not later physics trajectories.
Fracture state only persists within one call and committed output is unchanged on error.
No archive, socket, GPU, real character rig, game-room lifetime, or replay integration is built.

## ABI Layout Specification (Linux x86-64, C11 / C++20 / Python `ctypes`)

All 5 exported `KpuAuthored*` structs are standard-layout, trivially copyable, 8-byte aligned,
and locked by compile-time `static_assert`s in `kpu_authored_scene_v1.cpp`, `check.cpp`, and
`l159_abi_asan_tests.cpp`. Explicit `padding` fields are validated at runtime and **must be `0`**
(any non-zero `padding` value causes `kpu_authored_scene_v1` to return `-1` without mutating
caller output buffers).

### `KpuAuthoredGeometry` (`sizeof == 144`, `alignof == 8`)

| Field | Type | Offset (B) | Size (B) | Validation / Contract |
| --- | --- | ---: | ---: | --- |
| `center` | `double[3]` | 0 | 24 | Box center in metres; `abs <= 16` |
| `attitude` | `double[4]` | 24 | 32 | Unit quaternion WXYZ (`\|norm2 - 1\| <= 1e-7`) |
| `half` | `double[3]` | 56 | 24 | Box half-extents in metres |
| `rig_origin` | `double[3]` | 80 | 24 | Rig root origin in metres; `abs <= 16` |
| `rig_attitude` | `double[4]` | 104 | 32 | Unit quaternion WXYZ (`\|norm2 - 1\| <= 1e-7`) |
| `seed` | `uint32_t` | 136 | 4 | Deterministic PRNG seed |
| `padding` | `uint32_t` | 140 | 4 | **Must be `0`** (`padding != 0` rejected with `-1`) |

### `KpuAuthoredJoint` (`sizeof == 48`, `alignof == 8`)

| Field | Type | Offset (B) | Size (B) | Validation / Contract |
| --- | --- | ---: | ---: | --- |
| `parent` | `int32_t` | 0 | 4 | Root joint `id == 0` must be `-1`; others `0 <= parent < id` |
| `padding` | `uint32_t` | 4 | 4 | **Must be `0`** (`padding != 0` rejected with `-1`) |
| `local_point` | `double[3]` | 8 | 24 | Root-local joint position in metres |
| `radius` | `double` | 32 | 8 | Root `0.0`; non-root `[0.01, 0.25]` m |
| `inverse_inertia` | `double` | 40 | 8 | Root `0.0`; non-root `(0.0, 10.0]` `(kg·m²)^-1` |

### `KpuAuthoredControl` (`sizeof == 64`, `alignof == 8`)

| Field | Type | Offset (B) | Size (B) | Validation / Contract |
| --- | --- | ---: | ---: | --- |
| `tick` | `uint32_t` | 0 | 4 | Strictly increasing positive simulation tick |
| `padding` | `uint32_t` | 4 | 4 | **Must be `0`** (`padding != 0` rejected with `-1`) |
| `from` | `double[3]` | 8 | 24 | Sweep start position in metres (`abs <= 16`) |
| `to` | `double[3]` | 32 | 24 | Sweep end position in metres (`0.0001 <= \|to-from\| <= 4.0`) |
| `impulse` | `double` | 56 | 8 | Sweep impulse in N·s (`0.0 < impulse <= 24.0`) |

### `KpuAuthoredHit` (`sizeof == 144`, `alignof == 8`)

| Field | Type | Offset (B) | Size (B) | Validation / Contract |
| --- | --- | ---: | ---: | --- |
| `tick` | `uint32_t` | 0 | 4 | Matching control tick |
| `kind` | `uint32_t` | 4 | 4 | `0=miss`, `1=prop`, `2=rig`, `3=uncertain` |
| `joint` | `uint32_t` | 8 | 4 | Hit joint index when `kind == 2`, else `0` |
| `shard_count` | `uint32_t` | 12 | 4 | `20` once fractured, else `0` |
| `fraction` | `double` | 16 | 8 | Sweep contact time fraction in `[0, 1]` |
| `point` | `double[3]` | 24 | 24 | World-space contact point (m) |
| `impulse` | `double[3]` | 48 | 24 | World-space impulse vector (N·s) |
| `anchor` | `double[3]` | 72 | 24 | Joint parent anchor in world space (m) |
| `torque` | `double[3]` | 96 | 24 | Torque impulse `(point - anchor) x impulse` (N·m·s) |
| `angular_delta` | `double[3]` | 120 | 24 | `torque * inverse_inertia` (rad/s) |

### `KpuAuthoredShard` (`sizeof == 1928`, `alignof == 8`)

| Field | Type | Offset (B) | Size (B) | Validation / Contract |
| --- | --- | ---: | ---: | --- |
| `vertices` | `uint32_t` | 0 | 4 | Active vertex count (`<= 64`) |
| `triangles` | `uint32_t` | 4 | 4 | Active triangle count (`<= 128`) |
| `xyz` | `double[64][3]` | 8 | 1536 | World-space vertex coordinates (m) |
| `faces` | `uint8_t[128][3]` | 1544 | 384 | Triangle vertex indices (`< vertices`) |

## Verification Commands (Standard, Single-Symbol Whitelist, ASan/UBSan)

```sh
# 1. Standard build (compiles check with 7/7 ABI static_asserts + authored_scene with 5/5)
make -C engine_physics_next all authored_scene OUT=/tmp/verify_std

# 2. Single-symbol export whitelist check (must output only kpu_authored_scene_v1)
nm -D --defined-only /tmp/verify_std/libkpu_authored_scene_v1.so

# 3. Python ctypes layout & physics regression
python3 -B engine_physics_next/check_authored_scene.py /tmp/verify_std/libkpu_authored_scene_v1.so

# 4. ASan/UBSan strict-FP build and L159 ABI/ASan regressions
make -C engine_physics_next all OUT=/tmp/verify_asan \
  CXXFLAGS="-O1 -g -std=c++20 -Wall -Wextra -Werror -fPIC -ffp-contract=off -fno-fast-math -fno-associative-math -fsanitize=address,undefined -fno-omit-frame-pointer"

# 4a. Full L159 regression (7-struct ABI static_asserts + FFM + fracture + kpu_authored_scene_v1)
g++ -O1 -g -std=c++20 -Wall -Wextra -Werror -fPIC -ffp-contract=off -fno-fast-math -fno-associative-math \
  -fsanitize=address,undefined -fno-omit-frame-pointer -Iengine_physics_next \
  engine_physics_next/l159_abi_asan_tests.cpp engine_physics_next/kpu_authored_scene_v1.cpp \
  -o /tmp/verify_asan/l159_abi_asan_tests
/tmp/verify_asan/l159_abi_asan_tests

# 4b. Header-only quick check (7-struct ABI static_asserts + FFM + fracture, without linking kpu_authored_scene_v1.cpp)
g++ -O1 -g -std=c++20 -Wall -Wextra -Werror -fPIC -ffp-contract=off -fno-fast-math -fno-associative-math \
  -fsanitize=address,undefined -fno-omit-frame-pointer -Iengine_physics_next -DL159_HEADER_ONLY_ABI_CHECK \
  engine_physics_next/l159_abi_asan_tests.cpp -o /tmp/verify_asan/l159_abi_asan_tests_header_only
/tmp/verify_asan/l159_abi_asan_tests_header_only
```
