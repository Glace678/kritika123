# Kritika macOS 2015–2026 Compatibility Runtime

- **Apple Silicon (M1–M4, macOS 11–16 / 2020–2026)**: Launches 32-bit `JFZR.exe` through Rosetta 2 (`arch -x86_64`) + Wine/CrossOver/Whisky + DXVK + MoltenVK (Metal argument buffers enabled, Retina HiDPI scaling & SDL2 GameController enabled).
- **Intel Mac (macOS 10.11–10.15 / 2015–2020)**: Launches directly on x86_64 Wine with WineD3D OpenGL fallback so older GPUs without Vulkan/Metal2 still boot cleanly.

## Usage

```bash
# Dry-run launch plan inspection (default, safe read-only)
KRITIKA_GAME_ROOT="/path/to/Kritika" ./kritika-macos-play.sh

# Execute launch when ready
KRITIKA_DRY_RUN=0 KRITIKA_GAME_ROOT="/path/to/Kritika" ./kritika-macos-play.sh
```

## Verification

```bash
python3 -B test_macos_host.py
```
