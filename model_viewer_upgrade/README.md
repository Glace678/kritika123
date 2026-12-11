# Skinned GLB exporter for a separately installed viewer

No file in either pinned repository is named KritikaModelViewer. This adapter takes the viewer's **declared interchange**, not an undocumented binary layout. It does not replace a game executable or imply a native-reader certification.

After the viewer has exported a JSON object from legitimate local loose assets, run:

```powershell
python tools/p6_skeleton_anim_engine.py scene.json --glb reviewed.glb
```

`version: 1`; bones have a unique name, parent (-1 for a root), 16 column-major inverse-bind matrix entries and optional local translation, unit rotation (xyzw) and scale. Primitives contain triangle indices, positions, normals, local joint indices and four weights per vertex; each local palette maps up to 70 slots to the full skeleton. Channels have bone index, type (rotation/translation/scale), strictly ordered seconds and values. Specify "attachmentBones" and an optional "loop" flag to check links and seam continuity. See the executable legal fixture in `tools/test_p6_assets.py` for input/output details.

An optional `nativeMap` references exact old IEEE float spans and immutable input SHA-256s emitted by a separately verified reader. A new output directory is required; original game files are never written. Do not invent offsets for an unfamiliar native revision.

Standard: [Khronos glTF 2.0](https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html).
