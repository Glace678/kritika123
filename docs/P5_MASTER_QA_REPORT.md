# 《疾风之刃》五期全栈重构 — 客户端覆盖层总控质量门禁终审报告（S10 Stage 2 Certified）

- **审计角色**：S10（`QA-Chaos-Gate` — 总控质量门禁、混沌故障注入与独立打假审计官）
- **终审与真机复验日期**：2026-12-10（合入 `origin/main` 并完成 S04–S10 全缺陷收口后的 Windows 11 真机复验）
- **目标仓库**：`kritika123`（`feat/gemini-p5-nightmare-client`，`overlay.sha256` 34 项清单完全对齐）
- **门禁执行模式**：`--stage2-full --strict`（最高严苛等级，零漂移豁免）
- **终审结论**：**`OVERALL_STATUS = PASS`（Windows 11 真机实测 Gate 1/2/4/5 全绿，Gate 3 静态 Lua 5.1 零违规且诚实标注本机未安装 `lua5.1` 二进制 -> `SKIP_UNAVAILABLE`，`warnings = []`，`failures = []`，`BLOCKER = 0`）**

## 一、Stage 2 终审门禁标准复现命令

```bash
python tools/p5_master_overlay_gate.py --stage2-full --strict
# 在安装有 lua5.1 的环境（如 Linux CI）追加 --require-lua 强制执行 Gate 3 真实 Lua 5.1 运行时单测：
# python3 tools/p5_master_overlay_gate.py --stage2-full --strict --require-lua
```

## 二、`p5_master_overlay_gate.py --stage2-full --strict` 五大门禁实测结果（Windows 11 真机）

| 门禁模块 | Stage 2 严苛校验标准 | Windows 11 真机实盘量化指标 | 终审判定 |
| :--- | :--- | :--- | :--- |
| **Gate 1**<br>PowerShell 5.1 & `.cmd` 合规扫描 | 全量 `.ps1` 强制首部 `\xEF\xBB\xBF` UTF-8 BOM + `100%` `\r\n` CRLF + 零 PS7 算子 + **真实 Windows PowerShell 5.1 AST 解析器**；`.cmd` 强制纯 ASCII + 无 BOM + `100%` CRLF | 扫描 `14` 个 `.ps1` 与 `3` 个 `.cmd`：`windows_ps51_ast = PASS (PS51_AST_OK)`、`ps1_violations = []`、`cmd_violations = []` | **PASS** |
| **Gate 2**<br>C# 5.0（`/langversion:5`）静态扫描 + 真实 `csc.exe` 编译 | 逐字符剥离注释/字符串拦截 C# 6+ 语法与括号失衡 + **调用真实 `.NET Framework v4.0.30319\csc.exe /langversion:5 /platform:x86`** 编译临时产物并清理 | 扫描并实编 `kritika_test/tools/KritikaLauncher.cs`（**`2,626` 行**）：`windows_csc5_compile = PASS (returncode=0)`、`violations = []` | **PASS** |
| **Gate 3**<br>Lua 5.1 静态合规与运行时单测 | 全仓 `.lua` 静态扫描（拦截 `goto`/`::label::`/`//`/`&`/`|`/`table.unpack` 与括号失衡）；若宿主存在 `lua5.1` 则实跑字节码编译与运行时单测，否则在不传 `--require-lua` 时诚实报告 `SKIP_UNAVAILABLE` | 全仓 `6` 个 `.lua` 静态 Lua 5.1 检查 `static_syntax_errors = []`；当前 Windows 11 宿主未安装 `lua5.1` 二进制，诚实报告 `SKIP_UNAVAILABLE`（Linux `Lua 5.1.5` 基线已完成全部运行时单测） | **SKIP_UNAVAILABLE**<br>（静态 `0` 违规） |
| **Gate 4**<br>XML/JSON 良构、34 项清单、幂等回滚与原生套件 | 全仓 XML 良构且零 DTD/XXE；全仓 JSON 零重复键；`overlay.sha256` 34 项零漂移；隔离沙盒幂等 `apply`×2 / `rollback`×2 / 篡改拒收；并实跑 `tools/test-server-wrappers.py` 与 `tools/test-overlay.ps1` | `21` 个 XML `0` 错误；`16` 个 JSON `0` 错误；**`overlay.sha256` `34/34` 对齐**；`test-server-wrappers.py` `PASS`（2/2）；`test-overlay.ps1`（含全新 `autocrlf=true` 克隆验证）`PASS` | **PASS** |
| **Gate 5**<br>Git 红线、密钥与虚假性能宣称扫描 | 拦截任何 `> 10 MiB` 大文件、违禁二进制（`.exe/.dll/.db/.rar/.zst/.alp/.alph/.bik/.fsb/.jar/.class`）、硬编码密钥及虚假性能宣称 | 扫描工作树 `122` 个文件：`oversized_gt_10mib = []`、`forbidden_binary_files = []`、`hardcoded_secret_hits = []`、`fabricated_perf_claim_hits = []` | **PASS** |

## 三、客户端专项子系统 Windows 11 真机独立实跑抽检汇总

1. **S04 公式对拍引擎与边界文档纠偏**：`tools/p5_formula_crosscheck.py` 跨平台自动发现本地 `kritika_test/ser/resource-minimal` 与只读 `jfzr.db`（`as_uri() + "?mode=ro"`），19 个公式脚本 SHA-256 100% 校验通过，并新增 600 组 `usePhase5Profile=true` 向量（覆盖平滑护甲、暴击软顶、背击钳位）；`docs/P5_BALANCE_PARITY.md` 已移除失实描述并精确对齐 `Enhance.lua` / `GetPrice.lua` 真实实现。
2. **S05 帧率步进、硬件评分与 C# 5.0 启动器**：`csc.exe /langversion:5 /platform:x86` 零警告实编 `KritikaLauncher.cs`（32 位 VAS `VirtualMemorySize64` 监控、S05↔S08 `HIGHDPIAWARE` 物理分辨率兼容与 `d3d9.dpiAware` 同步、RTX 5060 Ti 8GB / 独显 Vega / Intel Arc `(TM)` 修正、6 份 `profiles/console/*.xml` 接入、DXVK `dxvk.conf` 用户编辑保护）；`p5_hw_profiler.py --self-test`（RTX 5060 Ti 实查真实分 `5501` -> `tier5-flagship-240hz`）、`p5_pe_frame_pacing_audit.py --summary-only`、`p5_bench_frametime.ps1 -SelfTest` 全部 `PASS`。
3. **S06 Shader 验证器与 3 档 VFX 覆盖编译器**：修复 `p5_shader_verify.ps1` 在 Windows PowerShell 5.1 下 `List<T>` 强转崩溃缺陷并兼容 `register( s[0] )`，`-SelfTest` 与真实 `Resource\AppleMain\ClientShaders` 实跑均 `PASS`（exit 0）；`p5_vfx_analyzer.py --self-test` 优化目录定位后 `< 0.5 s` 完成；`p5_build_vfx_overlay.py --tier all` & `--verify` 落盘 `CustomOptionPatch.xml` 并明确声明 `fast_overlay_p4` 覆盖优先级。
4. **S07 客户端动作语义与顿帧**：`config/combat-feel-hit-freeze.lua` 完整移植帧率无关子帧插值 `P5SubFrameHitStop_OnUpdate`（纯 ASCII / Lua 5.1）；`p5_pe_camera_hitstop_re.py --verify`（9 RTTI + 13 C++ 锚点）与 `p5_action_semantics.py verify`（只读查真实 `jfzr.db` 126,146 行 `ActionInfo` 且不再向游戏 `Resource/` 写入未读 JSON）全部 `PASS`。
5. **S08 主机手柄与 4K/DPI 自愈**：核实真实客户端 `Resource\AppleMain\UI2\InputCommandPad.xml`（`3,651 B`）并同步 `InputCommandPad.template.xml` 与文档；`p5_display_dpi_guard.ps1` 修复 `SetProcessDPIAware()` 真机 DPI 检测（实测识别 `2560x1440 @ 125%`）、`File.Replace` 原子写、回滚 SHA-256 冲突保护与 `WS_EX_WINDOWEDGE` 清理，`-SelfTest` & `-CheckOnly` 全部 `PASS`；`p5_gamepad_re_audit.py --self-test` 与 `p5_build_console_overlay.py --self-test`（补齐 `TownMenuCursor` 全键位并读取已安装 `profiles/console/*.xml`）全部 `PASS`。
6. **S09 流式 `GKPA` 归档与 SDB/PE 桥接**：`p5_gkpa_inspector.py` 修复原始 LZMA1 精确限长与单遍 CRC-32，`--self-test`（峰值 `2.131 MiB`）及真机提取真实 `ClientShaders.alph`（`8/8`）、`Fan.alph`（`5/5`）、`Comm.alph`（`153/153`，`14.58 MiB`）全部 `0` 错误；`p5_sdb_blob_decoder.py --core-only --core-db StageList.db` 诚实区分 `container_integrity_ok` 与 `typed_header_bytes_parsed`（`439` 行 `100%` X65599 命中，`typed_byte_coverage_pct = 1.47%`）；`p5_zero_vs_jfzr_diff.py` 现场反汇编核验全部 6 处真实 `cmp` 指令 VA（`all_jfzr_cmp_checkpoints_verified = true`）并动态统计 SQLite 文件数。
