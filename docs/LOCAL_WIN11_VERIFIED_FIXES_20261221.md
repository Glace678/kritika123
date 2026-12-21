# 本机 Win11 实测已验证修复清单（2026-12-21）

本文件记录在真实 Windows 11 实机环境中通过全链路端到端实测（[`E:\kritika_e2e_bug_benchmark\`](file:///E:/kritika_e2e_bug_benchmark) 评分 `73/75`，基线 `10/75`，0 崩溃）验证的 5 项修复，供后续维护与 Phase 19 收尾直接继承，**严禁回退或破坏以下不变量**：

1. **SBF4 窄字符串编码修复（修复“进游戏人物完全无法移动”）**
   - 位置：`kritika_test/tools/compile_sbf4.py`
   - 根因：`JFZR.exe` 中 `Action::State::Id`、`Action::State::Params`（`<Params><item><key>/<value>`）及 `Buff::StateId` 等 31 处字段走 `IStreamReader::vtable[+0x28]`（`FUN_10066170`）按单字节 UTF-8 窄串 `std::string` 读取，遇 UTF-16LE 的第二字节 `\x00` 即截断为 1 字符，导致所有移动动作状态机失效（`0x1379` 水平位移 `0.000m`）。
   - 修复：新增 `NARROW_STRING_FIELDS` 并修正 `next_in_params` 上下文传播；重编 2,667 个 `Action/*.xml` 后城镇实测水平位移 `9.512m`。
2. **启动黑屏与 3D 悬浮孤岛地图消除（11.14s 黑屏 + 1.6s 3D 浮空图 → `0.00s`）**
   - 客户端二进制补丁（本机 `JFZR.exe`）：在 `.fast` 空洞（`VA 0x032CF700`，41B）于 `0x00d900f5` 挂钩检查 `GetStartupInfoW`，仅在 `STARTF_USESHOWWINDOW && wShowWindow == SW_HIDE` 时置 `param_9 = 0`（不带 `WS_VISIBLE`、调用 `ShowWindow(SW_HIDE)`）；直接双击 `JFZR.exe` 行为 100% 不变。
   - 启动器改造：`kritika_test/tools/Launcher/GameProcess.cs` + `Win32Interop.cs` 改用 `UseShellExecute=true` + `ProcessWindowStyle.Hidden` 启动，并通过零跨进程阻塞的 `EnumWindows` + `GetWindowRect` 轮询窗口，待服务端日志出现 `ChannelList op=0x7E0B` 再等 `1100ms`（Scaleform 完成 2D 频道界面绘制）后一次性 `SW_SHOW` + Z-order 置顶显现。
3. **切频道卡等 `9.42s–10.80s → 0.54s`（20x 提速）**
   - 补全 `compile_sbf4.py` 兼容 `Avatar.xml` 旧式 `<MeshPaths><item type="resource" value="..."/>` 容器结构及宽容数值解析，将 `ItemList` + `ItemPackageInfoList` 编译为 SBF4。
   - 修补本机 `allmCommonDLL_NoOpt.dll` 文件偏移 `0x78771`（`VA 0x10079371`，`0f 84 07 05 00 00` → `e9 08 05 00 00 90`），消除 35 万+次 `class type name is not same` 冗余日志拼装。
4. **进城镇地图加载 `10.62s → 6.39s`（缩短 4.24s，0 崩溃）**
   - 将 `Projectile`、`Buff`、`UpgradeInfo`、`Quest`、`Title`、`Skill` 编译为 SBF4；明确跳过并保留明文 XML 的已知 SBF4 边界文件：`Class/Warrior.xml`、`NpcList/99_TestNpc/TestNpc.xml`（`hash=497939`）、`Stage/Pop/Pop_Advent_St03.xml`（`name=item`）。
