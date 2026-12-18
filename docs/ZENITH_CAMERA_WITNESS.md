# GV-22 camera spring: independent numeric witness

This test covers §4.3.2's public Linux `kpu_camera_spring` visual operator,
not the Windows renderer or its gameplay event wiring. It does not mark the
full cold-matrix GV-22 complete. The existing 10,000-seed C++ regression
remains separate, unchanged and runnable.

Use a fresh independent challenge (32 random bytes, lower-case hex). Save the
expected value separately, not from the result manifest. In at least 512 MiB
of private scratch space with GNU Make and a C++20 compiler:

```sh
CHALLENGE="$(python3 -c 'import secrets;print(secrets.token_hex(32))')"
python3 -B client/tools/zenith_camera_witness_capture.py \
  --output "$WORK/new-camera-evidence" --challenge "$CHALLENGE"
python3 -B server/tools/zenith_camera_witness_verify.py --source client \
  --evidence "$WORK/new-camera-evidence" --expected-challenge "$CHALLENGE"
python3 -B server/tools/test_zenith_camera_witness.py --source client \
  --evidence "$WORK/new-camera-evidence" --expected-challenge "$CHALLENGE" --work "$WORK"
```

The capture accepts only a new output directory and spawns three fresh Python
processes loading the library freshly built by this same capture using
`make -j1 ultra`. `build.json` binds exact source hashes, cold library and
log hashes, and build time window. `runs.json` binds process identities,
windows, and SHA-256 of each trace. The independent verifier reads but never
loads or executes the binary. A trusted new challenge, per-lane initial
conditions, and explicit headers distinguish stale/exchanged records. These
are local provenance checks, not authenticated remote hardware attestation.

## Binary trace v1

Each lane is `run-0.bin`, `run-1.bin`, or `run-2.bin`. No compression, native
padding or endianness assumptions.

- Header: little-endian `<8s32s32s32sBI`: ASCII `ZCAM22V1`, challenge,
  canonical source inventory SHA-256, library SHA-256, lane byte, PID u32.
- Rows: little-endian `<4H12d`: trial, FPS, start tick, end tick, then four
  binary64 positions, four binary64 velocities and four signed interval
  peaks, all in x, y, z, FOV order. Position uses meters for xyz and radians
  for FOV; time uses seconds, one tick = 1/720 s. The future impulse is not
  included in the velocity observed at a preceding interval's endpoint.
- Timeline: three trials per lane, FPS 30/60/144/240 in order, increasing
  0–720 ticks. Nonzero starting position and velocity differ by channel and
  lane. Impulses occur at 37, 113, 271, 601 ticks. Requests split at impulse
  times without moving the impact onto the nearest rendering frame.

The verifier reconstructs position and velocity from independent initial
conditions plus the sum of Green-function impulse responses. It compares
the endpoint displacement, velocity and envelopes, and brackets roots of
the analytical derivative inside each interval for the signed continuous
peak. Four-rate comparisons use continuous maxima and the common time grid
(including impulse boundaries) for envelopes. Each threshold is strictly
less than 1e-5 in its declared units. The negative control changes only one
FOV peak then recalculates its manifest hash; the numerical check must still
reject it. A swapped/rehashed lane and incorrect expected challenge are
also rejected.
