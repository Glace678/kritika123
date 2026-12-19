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
