# Kritika Local Client & Shared Resource Overlay (`Glace678/kritika123`)

1:1 drop-in overlay transit repository for local Windows `E:\疾风之刃`:

- `kritika_test/` -> overlays `E:\疾风之刃\kritika_test\` (launchers, `systemconfig.xml`, resolution/UI/performance configs, minimal SWF patches or patch scripts).
- `Resource/` -> overlays `E:\疾风之刃\Resource\` (shared client/server `Common/Script/Formula/*.lua`, `Common/Database/*.xml`, `FontConfig_zh-Hans.txt` delta/overrides for single-player zero-paywall rebalance so client tooltips & formulas match the server 100%).
- `tools/` -> offline analysis, ALP/SDB/SWF inspection & deterministic patcher scripts, plus verification scripts.
- `apply-to-local.ps1` / `rollback-local.ps1` -> safe one-command backup, apply, and rollback on Windows.

> Do NOT commit `.exe`, `.dll`, `.db`, `.rar`, `.zst`, logs, credentials, or any file > 50 MiB.
