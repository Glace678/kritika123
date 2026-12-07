# P4-Track1：启动、进城、144 Hz 配置与 PhysX

以 [bf52063](https://github.com/Glace678/kritika123/commit/bf520632c75f9ebabb5ca3af13e35c7cda045848) 为基线。此工作限于已有授权的本地离线客户端。生成的新覆盖只在本机读取；不发布游戏可执行文件、原始数据、着色器、字体、账号或日志。没有在云端启动实际客户端，没有测得新帧率或加载用时。

## 1. 证据、保守默认值和单位

本次从用户资料包读取注册清单、画质、资源列表和 Windows 基线；补用同一指纹的本地 PE32 和字体表。PE32 客户端 SHA‑256：`89c09408c06ae749b5a3cfa353d476869e3c870f6c71744cdabab2e5ad5b2cd9`。复跑 `tools/audit-client-config.py` 定位 `0x004495D0` 的 496 个调用，可靠还原 490 项、71 节，六个不能可靠还原的调用单列。另核对 Option 读写证据 28 项。`ENGINE_CONFIG_CATALOG.json` 不包含凭证、服务器配置值或素材文本；分类为有客户端读取证据、仅客户端注册、共享／服务端候选、危险不写，以及证据不足。静态验证“有消费者”不等于“所有机器上确认生效”。

| 参数 | 本次策略 | 依据与风险 |
|---|---|---|
| `Physx.timestepinverse` | 平衡/高画质 60；快速物理 120 | 读取点 `0xCAE086`。120 的尝试成本更高，可能使 CPU 抢占上升；必须在同地图对白盒移动/碰撞测。不是把游戏逻辑帧率也改成 120。 |
| `Physx.interation` | 平衡/快速物理 8；高画质 10 | 注册默认 8，读取点 `0xCAE101`。迭代加大会增加碰撞求解开销；不承诺自动消除穿模。保留引擎实际拼写。 |
| `gpuHeapSize/hwPageMax/hwConvexMax` | 32 / 256 / 2048，不增大原生上限 | 分别 `0xCAD996/0xCADACA/0xCADA2E`。在未测内部分配单位、硬件后端与计量前，不把配置数字都当成 MiB。 |
| `meshCacheSize`、`flags` | 不改，沿用原读值 | `meshCacheSize` 登记默认 `4294967295`、读取 `0xCADB6A`。不能证明是 MiB 或等价固定预算；不把无符号哨兵再当新内存池。`flags` 不试探未知位。 |
| `loadstaticobject / enablevisualization` | true / false | `0xA1C586 / 0xCADE5D`。保留静态碰撞、不要绘制物理调试层。 |
| `Cache.*CacheMemory` | 总计 188 / 256 / 128 MiB | 四处读点 `0xD6B198 / 0xE6E038 / 0xE6E558 / 0xE6E6B8`。超限档位由启动器拒绝。 |
| `Graphics.BackgroundLoadMipmap`、`preload.usemappreload`、`dev.emptyworkingset` | true / true / false | 对应 `0xF34BDB / 0x1F7D703 / 0x1F6A2F2`；不在加载间主动清工作集。 |
| `BatchRendering`、`BackBufferCount`、`MultiThreaded` | 不往系统 XML 写 | 发现 D3D9 设备配置和使用点，但没有证明等同于 `systemconfig.xml/Graphics` 中的三个键。尤其不强开多线程，不重建交换链。 |
| 前后台帧率、阴影、后处理 | 各档前台 144、后台 60，档位可将同步设为 0 | 只写已证实的 Option 键；按档位调整 FXAA、阴影、模糊、物件量、特效密度、视距、光晕及泛光。保留音量、键位和其他节点。不限帧与真正 144 Hz 桌面不是同一回事。 |

### 32 位设计预算

参考 PE header 的 Characteristics 为 `0x0123`，LAA 位确实开启。在 64 位 Windows 上理论用户虚拟地址上限为 4 GiB；不能把 RTX 显存容量等同于 32 位可用地址。实际碎片、D3D9 映射及 PhysX/SDB 动态分配由 Windows A/B 记录验证。下表是可计算的**上限预算分配**，不是实测占用。预警保留 512 MiB，不以触顶为通过条件。

| MiB | 平衡 | 高画质 | 快速物理 |
|---|---:|---:|---:|
| AnimationFormat / SharedTexture / SharedEffectTexture / SharedMapObjectTexture | 48 / 96 / 20 / 24 | 64 / 128 / 32 / 32 | 32 / 64 / 16 / 16 |
| 写入的四个缓存合计 | 188 | 256 | 128 |
| 未分配预算（引擎、SDB、D3D、PhysX、线程栈和碎片共享，至 3,584 MiB 告警阈值） | 3,396 | 3,328 | 3,456 |
| Launcher 预读总字节上限（其自己的 OS 缓存访问预算，非 PE32 的保留空间） | 96 | 128 | 64 |

参考 [Microsoft：Windows 版本内存限制](https://learn.microsoft.com/en-us/windows/win32/memory/memory-limits-for-windows-releases)。A/B 不变更 LAA、Windows 全局设置或内存页缓存；若运行其他 32 位构建，不套用本表。

## 2. 六类原场景与本次措施

1. **GPU 评分**：资料夹记录 RTX 5060 Ti 过去有 4.2–5.8 秒启动基准；本机样本已凭 `geforce rtx 5060 ti=5501` 路线复核过。构建器保留全部旧表条目，为 NVIDIA GTX 10/16、RTX 20/30/40/50，AMD Radeon RX 5000/6000/7000/9000，以及 Intel Arc 独显目录的名称加精确值。厂商清单只证明型号，不证明所有 OEM Windows 字符串一定命中；未知名仍走原生回退。没有把 `5501` 编成野生“level”字段。来源：[NVIDIA 580.119.02](https://download.nvidia.com/XFree86/Linux-x86_64/580.119.02/README/supportedchips.html)、[AMD 型号规范](https://www.amd.com/en/products/specifications/graphics.html)、[Intel Arc 独显目录](https://www.intel.com/content/www/us/en/ark/products/series/227960/intel-arc-dedicated-graphics-family.html)。
2. **同步 XML**：原资料 `LoadState:0` 约 45–51 秒，包含 2,776 条 ActionList 项。Action 与其他路线的 Lua 不改；不转 UTF‑8、不压一行、不换 VFun 归档。仅在明确选择 zh-Hans 时，为默认字体做保守差集，中文备用文件同目录原字节复制/硬链接。实际样本 229,930 个韩文键、292,721 个中文键；删除 229,858 个覆盖明确的韩文键，留下 58 个独有键及 14 个无法严格辨认中文引号边界的候选键。30,634,106 → 9,063 字节，减少 30,625,043 字节**解析输入**，不是实盘一定减少同等空间。中文备用默认原字节复制；已确认本地支持 NTFS 硬链接的可显式使用硬链接，失败回退复制。两个路径共享 inode 时不要编辑任一侧。
3. **进城与预加载**：用户基线 `LoadState:20` 停顿约 25–31 秒。实际 DBList 有 299 条资源字段、292 个不同路径；四个经常建议裁切的大表均由客户端可见 DBList 引用。静态没有证明客户端的预览、任务或特定 UI 路径永不动态查询它们；也没有用旧最小化运行包的文件体积冒充原 156.7 MB 列表全量。新覆盖默认置空 **0** 张表，不继承老 `fast_overlay` 的空表给这组基准。旧版已安装的覆盖树保留。新的 `GlobalPreloading.xml` 分析发现 0 个活跃项（文件很多内容在注释里）；`MapRenderTimeInfo.xml` 有 34 个活跃地图路径，不能按路径跨时间／图块去重。实际未修改这两文件；合成夹具验证同作用域完全重复可去除。缺失资源只有在给定完整挂载索引时报告，不从不全的原始包臆断。
4. **物理与纹理缓存**：提供三档，量化预算见上。正常安装后的传统 `systemconfig.xml` 不加新键；命令显式选档后由启动器从现有设置构造暂用配置，应用最少字段，不抹掉用户原配置。
5. **高刷／画质**：真正写的是 `ForegroundMaxFrameRate/BackgroundMaxFrameRate`；由三个原画质预设原位替换两个 float 字段，其余内容、BOM 与换行不变。原 `DependentOption.xml` 在第 10 行出现两个属性间缺分隔符，不重新序列化、不改动。`TextureConstants.xml` 与三份 `.fx` 原样。`P4_SHADER_AUDIT.json` 对原始文件哈希和片元入口清点：DamageFont 和 Texture 都是 1 个 `tex2D` 与一次相乘；Silhouette 是 1 个采样及 `pow(...,2.2)`；这些是源语句，不是硬件指令数。Linux 缺原生 D3DX/配套 include，不能伪造编译后的指令槽；Windows 可用 [Microsoft FXC](https://learn.microsoft.com/en-us/windows/win32/direct3dtools/dx-graphics-tools-fxc-using) 和完整 Resource 跑本仓工具获取。
6. **窗口与启动器**：v4 只在自己进程内用 2 个有边界的后台线程预热，最长 6 秒、每文件最多 40 MiB，文件打开是只读且不把大文件都装入托管内存。客户端窗口出现即请求停止预热，不提高客户端全进程优先级。进程退出收回托盘、临时配置和本次启动器实例；只向同一 PID 的本地自启服务端发既有停止命令，不能得到回应时不强杀数据库。跳过零线程僵尸条目。GPU 初次模式仅 `EnumDisplaySettings` 枚举与本地 Option 文件修复，不改变系统显示设置；损坏的个人配置先保留副本，找不到可解析的备份则拒绝覆盖。托盘选择下次启动档位，不在当前游戏中重置 D3D9。

## 3. Windows 使用与测量

先完成纯源覆盖的安装和回滚检查。本 PR 不碰原始资源或存档；常规覆盖安装仍依清单安装仓库中已有的三个 Lua 配套公式，本次不修改它们。已有 `option.xml`、生成后的 `fast_overlay_p4`、已有启动器 EXE 不受安装/回滚直接替换；回滚后若已重新编译过启动器，应从回滚后的源文件重建，或手动切回原启动快捷方式。命令示例（替换为实际本机路径）：

```powershell
.\apply-to-local.ps1 -GameRoot 'E:\疾风之刃'
& 'E:\疾风之刃\kritika_test\tools\build-native-launcher.ps1' -CreateShortcut
python tools/build-fast-overlay.py --resource-root 'E:\疾风之刃\Resource' --spec-root 'E:\P4\engine-spec' --output 'E:\疾风之刃\kritika_test\fast_overlay_p4' --locale zh-Hans
python tools/build-fast-overlay.py --verify --output 'E:\疾风之刃\kritika_test\fast_overlay_p4'
& 'E:\疾风之刃\kritika_test\KritikaLauncher.exe' --profile balanced-144hz --fast-overlay
.\tools\bench-client-perf.ps1 -GameRoot 'E:\疾风之刃' -Pairs 5 -Profile balanced-144hz -PresentMonExe 'E:\tools\PresentMon.exe'
```

不要在其他本地语言下生成/使用只含 zh-Hans 差集的覆盖；省略 `--locale` 即不生成字体覆盖。程序始终先检查已生成覆盖目录清单，拒绝路径链接及未列出的资源条目。生成进程若更改一代已有覆盖，旧版本换名为 `fast_overlay_p4.previous`，`--rollback` 可交换两代；删除已知不需的旧版本由用户决定。不要在游戏运行时构建或回滚覆盖层。

建议双击生成的 WinExe / LNK 以避免控制台；老 `启动游戏.cmd` 仍保留 PowerShell 回退。`--repair-option`、`--self-test [--self-test-out FILE]` 保留；刷新同步可显式 `--refresh-lock 0`，前台上限可 `--foreground-fps 144`。只在需要日志时开 `--diagnostic`，本地日志与转储可能含私有信息。

基准自动交替 AB/BA，A 是同一个客户端、原资源且无新预热或新档位；B 是所选档位和经过哈希验证的新覆盖。每轮恢复原 Option 字节以免上轮影响。两组使用同一角色、同一服务端状态与预设进城线路，在同一刷新率、原生窗口大小和前台条件下采集。角色选择和进入城镇需操作员正常完成；脚本不输入登录资料、不读取或生成网络封包。在可选 `-ServerLogPath` 供应确知的本地服务日志时，仅从试验追加部分提取标志。A/B 两组均开同一类诊断日志，因此测的是有日志的相对结果，不同配置的结论不可混用。

时间戳分两类：启动器用 Stopwatch 记录服务端端口可用、准备显示、客户端子进程及首个可见窗口；WorldStatus/Gateway/JoinVillage/StageLoadRequest/VillageLoadEnd 是观测到日志的时间（75 ms 轮询目标、不等于服务器发包时刻）。日志不产生某标志就留空，日志换代或混序不填零。PresentMon 启动后只跟本次子进程 PID 且取入城后的采样段，统计 P50/P95/P99、慢 1% 平均帧时的倒数；要报告 1% Low，还要有足够样本和同相机动作。参考 [PresentMon Console](https://github.com/GameTechDev/PresentMon/blob/main/README-ConsoleApplication.md)。虚拟地址预警来自进程字节计数，不是最大连续空闲块。

## 4. 验收边界

- 云端：参考二进制静态审计、注册目录重建、实际资料的精确字体差集和 GPU 映射、覆盖输入未写回与两次构建相同、合成快照回滚、PS7 解析和安装回滚、C# 5/Framework 4.0 引用编译；客户端公式和匹配的离线 SQLite 原样进行验收。
- Windows 待验：原生 PowerShell 5.1、D3D9 老卡/新卡/OEM 字符串、系统显示器 144 Hz、实际启动/进城/切图各阶段、1% Low、实际 PE32 峰值与碎片、60/120 Hz 物理稳定性、FXC 编译槽数及画质防回归。既有客户机基准是输入资料，不是本改动收益。
