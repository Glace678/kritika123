# 客户端配套：从用户入口找到源码

从仓库根操作。这里只验证自有工具、窗口、渲染和声学组件；不要启动第三方游戏，也不要写原始资源目录。

| 用户入口或问题 | 实际源码 | 先验证什么 |
|---|---|---|
| 不知道某个工具怎么开 | [统一 CLI](../tools/kritika_ctl.py) | `python tools/kritika_ctl.py --help` 查看此版本入口；子命令的参数传给实际实现，不另抄一套脚本。 |
| 启动器、高级设置和热键 | [启动器](../kritika_test/tools/KritikaLauncher.cs)、[原生设置窗口](../kritika_test/tools/Launcher/PlayerSettingsWindow.cs)、[热键入口](../kritika_test/tools/Launcher/InGameSettingsAccess.cs) | WinForms 出现设置窗口才算打开；错误对话框或编译成功都不能代替窗口验收。 |
| XML 编译为 SBF4 | [全量编译入口](../kritika_test/tools/compile_sbf4.py) | 原目录只读，写入独立输出目录。分开统计落盘并重开核对、保留原明文、严格拒收；不猜缺失类型。 |
| 金币/强化显示与服务端不一致 | [统一公式入口](../tools/kritika_ctl.py) → [多公式](../tools/formula_parity_five.py)、[万级向量](../tools/formula_parity_vectors.py) | `formula-parity fees|prices|five|vectors` 四选一；`five --strict-all` 不放行仍有差异的公式，`vectors --server-repo <服务端目录>` 才有实编 Java 对照。 |
| 相机、屏幕中 64 个伤害数字 | [C 接口](../engine_physics_next/zenith_camera.cpp) → [布局](../native_runtime_bridge/camera_director/coulomb_damage_hud.hpp)；[双房实测](../engine_physics_next/camera_gallery.cpp) | 不剔掉第一帧；同时检查 288 帧时间、重叠与出界。浏览器 HUD 是另一道门。 |
| 音频和倒带可视化 | [混音工具](../tools/p9_audio_mix.py)、[倒带页面](../model_viewer_upgrade/p18_replay_room/index.html) | 保留采样率/通道数和真实输入顺序；自动化页面或 PCM 指标不代表实体设备体验。 |
| 发束、布料跨帧率数值是否相同 | [衣物 ABI](../engine_physics_next/zenith_fabric.cpp) → [逐帧原生读取](../tools/zenith_physics_tests/fabric_timing_witness.cpp) → [三轮成对对照](../tools/zenith_physics_tests/fabric_paired_timing.py)；[Win/Linux 运行方式](../engine_physics_next/FABRIC_TIMING.md) | 两套程序加载各自的 DLL，核对 30/60/120/144/240 FPS 的所有帧。帧速测试不替代实际 GPU 或整机游戏验收。 |
| 字幕首帧或密集场景尖峰 | [密集格位与稀疏力计算](../native_runtime_bridge/camera_director/coulomb_damage_hud.hpp)；[原生两房实测入口](../engine_physics_next/camera_gallery.cpp) | 稀疏两两作用力使用自己的临时栈；不得从计时中去掉每次启动的第一帧。 |
| Windows 帧调度和内存队列 | `Launcher/FramePacingGovernor.cs`、`native/p18_job_arena` | 关闭已缓存的游戏窗口后重新找本进程的 HWND；x86 千帧队列跑 `make win32-queue-witness`。只有正对照有效的计量构建可以报告堆调用 0。 |
| SBF4 独立回读的索引槽 | [回读器](../kritika_test/tools/sbf4_roundtrip_verify.py) | 每槽按实际磁盘顺序存一组整数：前半是载荷偏移，后半是子索引。逐项核对字段、顺序、重复半径和最终耗尽；不要用少分配代替检查。 |

## 怎么验证

1. 新 PowerShell 会话先运行 `. D:\AstraTools\env_init.ps1`。工作分支 `feat/p23-astra-ultimate-client`，不改 main。
2. 公式入口例：`python tools/kritika_ctl.py formula-parity five --strict-all`。暂时改坏公式的对照只在独立临时副本运行；失败是结果，不能用预期值充当实测。
3. [Windows 原核验入口](../tools/WIN11_ONECLICK_VERIFY.ps1) 的退出码要连同分项证据一起看。只保存自有窗口截图、实测日志与允许提交的汇总，不把资源、数据库或用户文件打进仓库。

[展开完整职责索引](ARCHITECTURE_MAP.md) · [原五分钟手册与截至 CP017 的逐项故障/证据，完整保留](ENGINEERING_NOTES_THROUGH_P23_CP017.md)

### CP027：Windows x86 实测与计时器寿命

FramePacingGovernor 在没有目标、目标退出及已经释放时不再申请高精度计时；实际最小化仍切换后台优先级。在 x86 Native Tools 下用 mingw32-make msvc-win32-queue-witness OUT=D:/已有空目录 构建独立队列。MSVC 调试 CRT 计数与原 GNU 路线分开，不代表系统或 GPU 分配。

### CP028：SBF4 全量审计的排队边界

编译与只读审计共用 sbf4_work_queue.ordered_records，每个批次两份源文件，每个进程最多预排两批，按原路径顺序交付。审计的进程内回读不等于写盘验证；失败状态和退出码不能抹掉。

### CP029：SBF4 审计报告与已完成回执

审计失败可以返回非零退出值并交付完整逐文件报告，但写盘失败不能留下一个貌似完整的 JSON。编译和审计共用同目录临时写入、落盘同步、原子新建发布；已存在的最终路径不覆盖。

### CP030：全目录只读审计的顺序与吞吐

SBF4 审计按固定源路径次序分配每份结果的位置；任何一个进程先完成就补足待办，不再因为最早的一块慢而让另一进程空等。两进程最多积压四块；最终行序、每个文件的检查和严格拒收条件都没变。全量审计不是已写盘再读回的编译验收。

### CP031：SBF4 独立回读的报告何时可用

直接运行 sbf4_roundtrip_verify.py 时，指定的报告路径只在完整 JSON 成功刷盘后出现。同名旧报告不覆盖，临时写入失败不留下半份报告。标准输出仍保留原 JSON。只读审计、发布报告和完整游戏验收是不同的步骤。

### CP032：区分 SBF4 性能试验和全库验收

独立回读器按源 XML 的访问顺序读取二进制索引，只保留当前节点到根的字段和计数。它仍逐项验证字段次序、次数、值、浮点位和结束位置。全量只读审计一致不等于每份原文件都能编译；见证据索引中的真实分类。
