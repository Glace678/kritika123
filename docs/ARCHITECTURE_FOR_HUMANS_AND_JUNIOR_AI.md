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
流式关卡预取由 StagePrefetchScheduler 提交。PreemptiveTierQueue 只给每个资源保留最后一次优先级；旧排序条目过多就按原优先级、物理偏移和提交序号重建，不改变读取次序。运行 tests/test_l158_prefetch_scheduler.py 可检查真实本地包、双门换向和预算。

1. 新 PowerShell 会话先运行 `. D:\AstraTools\env_init.ps1`。工作分支 `feat/p23-astra-ultimate-client`，不改 main。
2. 公式入口例：`python tools/kritika_ctl.py formula-parity five --strict-all`。暂时改坏公式的对照只在独立临时副本运行；失败是结果，不能用预期值充当实测。
3. [Windows 原核验入口](../tools/WIN11_ONECLICK_VERIFY.ps1) 的退出码要连同分项证据一起看。只保存自有窗口截图、实测日志与允许提交的汇总，不把资源、数据库或用户文件打进仓库。

[展开完整职责索引](ARCHITECTURE_MAP.md) · [原五分钟手册与截至 CP017 的逐项故障/证据，完整保留](ENGINEERING_NOTES_THROUGH_P23_CP017.md)

### CP027：Windows x86 实测与计时器寿命

FramePacingGovernor 在没有目标、目标退出及已经释放时不再申请高精度计时；实际最小化仍切换后台优先级。在 x86 Native Tools 下用 mingw32-make msvc-win32-queue-witness OUT=D:/已有空目录 构建独立队列。MSVC 调试 CRT 计数与原 GNU 路线分开，不代表系统或 GPU 分配。

### SBF4：先区分写盘、回读和只读审计
独立索引回读先检查原 XML 标签与二进制键的顺序和数量。每个标签只出现一次时按序比偏移和子节点号；重复名、镜像 Radius 等仍使用完整的出现次数校验，不把少查字段当提速。
独立读回遇到旧产物对应的新 XML 数值超出声明类型时，保留旧文件，按文件名、类型和字节位置报告失败，继续验证同目录其余文件；总返回码仍为非零。CLI 的 exact_scientific_integers 用已落盘 int64 覆盖此条件。

- 要交付可用二进制：从 compile_sbf4.py 编译到新目录，再用 sbf4_roundtrip_verify.py 读回落盘文件。回读器沿原 XML 遍历二进制前序索引，逐项检查字段、顺序、次数、偏移和浮点位；它不依赖编译器的内存索引树。
- 只想知道哪些输入仍需原生字段证据：走 kritika_ctl.py build-turbo --audit-only，看逐文件状态和退出码。最多两进程、每块两份、最多四块待处理；先完成的先补任务，结果仍按原路径顺序排列。
- 报告只在完整 JSON 刷盘后以新文件发布，不覆盖已有结果。已验证、保留原明文、需要字段证据、无法编译分开报告。单独微基准或未落盘的编译摘要，都不能证明全库通过。

### Windows 原生窗口与职业攻略

--settings 只走 EntryCommands 的设置分派；保存与取消由 PlayerSettingsWindow 处理，画质预设不覆盖帧率、音量和热键。GM 传输在 GmApiClient，按钮、状态和错误提示在 GmConnectionWindow；构建必须使用各自的 .sources 清单。

通过 kritika_ctl.py build-book 登记真实 XML，用五张静态表核账后生成私有攻略库。同一物品在不同源表的行不能合并；只有当前参考卡用到的 ID 要求全库恰好一条对应本表记录。KritikaGM.exe --guides 读取生成的目录，/build 与 /coach 走自有 Java 控制台，不需要原版客户端。

### SBF4 字段与回读

sbf4_schema.field_for 返回字段类型和原值。值为 None 表示有嵌套索引的容器，空字符串仍是叶子。Context.inside 只缓存最多 2,048 个不可变路径转换，不缓存 XML 节点或商业文件内容。写入器和独立游标读取器各自走完索引和载荷；处理已有类型、树层级或版本时，先核对原文件读回，再跑 build-turbo 的全库审核。

### SBF4 目录范围
build-turbo 的实际编译和 --audit-only 必须用同一份实际源文件、同一个数据库根目录判定顶层 Action。Stage/Action 是关卡目录，不套用顶层动作字段规则。运行工具时所在的目录名不应改变产物或预审结果。

### 判断 64 字幕排版是否真的更快
从全新原生进程测两个房间各 144 帧，第一帧也计时；同时比对每个字幕的位置、缩放、几何数和画面边界。只看平均耗时会漏掉尖峰。此次按连续区间做快速去重保持输出一致，但三个候选进程仍有两个第一帧达到 15 微秒，P95 中位数也没改善，因此保留原实现。

### GM 的三种离线报告
GmBatchCommandPreview 输出预演状态，GmBatchDryRunReports 输出业务报告，GmAuditSnapshots 导出可离线核对的快照。三者都从正式构建清单编入同一个 x86 程序，不需要登录。GmAuditText 保留各自已有的换行与控制字符转义规则，别因相同 JSON 语义而改写历史字节。报告落盘后的摘要针对本次已序列化的内容。

### 原生 L160 入口
用 engine_physics_next 的 l160_check 运行原有凸体/接触断言和十二项数值门禁。双库模式用同一程序加 --matrix，并指定分别编译的 AVX2 和标量库；Windows 读取真实宽字符路径。两个相同库不能当作跨后端验证。同机切换编译模式不是另一台 CPU 或手机实测。

### 实时混音的两个原生验收入口
l167_rt_audit_probe 默认测试普通回调；--decay 测量真实静音衰减、浮点状态与滤波结果。普通可执行文件没有分配监听时返回 null，调用方不能当成零。单独链接 GNU 分配监听版，五类阳性对照全过后才记录回调事件数；Windows x64 的 new 符号不同于 Linux。

### 同一份混音 C 接口供 32/64 位宿主
mixer_api.h 是实现和 C 宿主的唯一原型来源。普通控制入口沿用 C 调用约定，32 位宿主注册函数、PCM 回调和四个房间入口使用 stdcall。不得从 64 位能调用推断 32 位契约正确。原生 DLL 必须用同位数的 C 宿主实际注册、取样、解绑，并通过既有 48 kHz WAV 回读；这不是实物音箱验收。

### Win32 音频分配回调的真实计数
l167_rt_audit_probe 的显式链接名称必须保留工具链的普通符号前缀。Win32 COFF 与 Win64 不相同，不能把 64 位成功当 32 位成功。没有拦截器的默认构建仍报告 null；只有 malloc/calloc/realloc、标量 new 和数组 new 五个阳性计数都生效，才报告音频回调的观测次数。

### Windows 先关闭 SBF4 磁盘映射再发布
编译器写临时文件并 fsync 后重新打开。小文件直接读字节；至少 1 MiB 的编译缓冲区与只读磁盘映射逐字节比较，再独立校验字段和索引、计算实际磁盘 SHA。字段出错也先释放临时视图、映射，再清理临时文件，不会用文件锁错误盖住真正的字段诊断，也不损坏旧输出。

### SBF4：每个字段解析一次，不跳过任何落盘核对
字段所有者和类型确定后再记录必要的原生兼容标签；普通字段不经过无用的计数支路。磁盘独立校验器一次遍历检查索引中每个键、顺序和出现次数。即使前面发现元素数不同，也要优先报告原有的索引次序错误；不能通过改类型、跳字节或吞错让全库变绿。

### 普通经济账本：直接传入原 Database 根目录
economy-bake --rules [Database] 按原布局读取根下 DBList/强化索引及 Item 子目录中的三张表，仍可传既有的五文件平铺摘录。若 Item 目录中的原表损坏，拒绝操作，不尝试旧平铺副本。Quest.xml 核对 SHA 后从同一缓冲解析；经济实验不代表实际玩家市场或全库 SBF4 编译。

### 自有 32 位声学队列与前后台调度
单线程句柄按原所有者的倒序直接处理声学片段，不再保留跨线程队列；双线程句柄把队列直接放在自己的实例中。两种模式仍调用同一 BVH，帧内不建场景或调整分配器。常规验证使用原生 msvc-win32-queue-witness；要在独立测试进程中实际显示、最小化并恢复本程序窗口，才显式运行 AdapterContract --pacing-restore-cycle。无交互时仍使用既有 --pacing-window-lifecycle。

### 声学墙体的两种入口
acoustics rays 只需标准 Python 和操作者选定的原生作业 DLL。声线按六个坐标一行，返回的序号与输入严格相同。共用墙体、材质与原生函数签名在 p18_acoustic_geometry；只有真正的 PCM 渲染才加载 NumPy。

### 伤害字幕定位与绘制分别计时
相机树把子节点的最早盒交时间带到栈里，实际命中仍由三角面决定；长距离擦过顶点时，Lens 用垂直距离分辨擦边和真正的空隙，不随行程扩大碰撞半径。
tools/win22_native_build.py 在一次冷构建内编译一份相机对象供展厅和字幕回归链接。新一次构建仍从源码开始，不复用上次产物。
kpu_hud_relax 决定标签位置。其后 kpu_hud_batch 按固定字形 UV 输出顶点，两段耗时不能混报。用 camera-gallery 导出双房展厅；把自编的 p18-camera-gallery.exe 及其摘要传给命令。

### 明文 XML 的物理编码入口
sbf4_xml_physical 分块读取带有效 BOM 且标记匹配的 UTF-8、UTF-16 文档，由 Expat 跨块解码。其他编码或旧声明仍走原标准化路径；sbf4_schema 继续检查根节点、字段和二进制语义。仅减少临时拷贝，不补猜商业字段。

### 从真实松散 XML 编译和核对 NPC 图鉴
松散物品证据用流式 XML 事件检查原有 Items/item/Id 路径。只取合法类型的第一个直接 Id，不把更深的字段或重复 Id 当命中；整个文件仍须读到末尾，语法错误按原行列报告。
用 kritika_ctl.py codex-items --database-dir 指向 Common/Database，配合 --static-db、--index 和仓外的新 --output，逐条核实任务物品 ID 与未闭合前置。报告分开列出精确登记、仅大小写匹配、未登记项和静态库证据，畸形 XML 不当作成功。旧归档模式仍使用 --archive、独立散列与 --locale-dir。
原生字幕布局先比每帧几何，再比计时。席位边界前后用相邻可表示浮点数核对，另检 384 个布局和 192 个边界布局；几何相同不能代替 288 帧零尖峰。Edge HUD 的通过条件另看真实 20 秒窗口，不用启动预览的 5 个样本。
独立 SBF4 回读对大于等于 1 MiB 的磁盘二进制使用只读映射，逐字段、逐偏移验证同一文件后再散列。小文件直接读取；拒收不发布回执。此处节省的是校验进程私有内存，不代表原版客户端进图或磁盘速度。
完整 SBF4 回执每个 JSON 标点都走底层缓冲文本流，最后再 flush、fsync、发布全新名字；保留竞争失败、原文件不覆盖及完整字节校验。写报告耗时不等于编译或进图耗时。
sbf4_audit.py 是只读核对，不发布覆盖包。显式 --jobs 1 时在当前进程顺序编译并独立读回；默认仍是双工作进程。ExpTable.xml 后 26 项超过字段声明的 32 位无符号上限，原生短表存的都是上限，不足以无损恢复这些数值；不要截断或改写原文件。
Windows 的可选关卡读回扩展：用与当前 CPython 位数匹配的 MinGW g++，执行 python tools/zenith_crc_build.py --output 全新仓外目录，再只为当前工具进程把这个目录加入 PYTHONPATH。verified.json 记录本机后端与源码、扩展摘要；不加路径时仍用纯 Python。没有安装游戏文件、修改系统 PATH 或取消逐文件校验。
普通 Stage XML 可直接由标准 Python 烘焙；含 DTD 的源须走原非展开 lxml 读器。stage-stream hint 先核唯一门及方向/距离，不预热就不遍历地图连接；近门仍按原声明返回并核实预热字节。stage_stream_witness 有任一分项失败会留下各项记录并返回非零。
SBF4 失败行也分别列出已实证的 numeric_normalizations 与尚未解决的 source_contract。原 PartyMiniGameInfo 四板 80 格能逐格核对；付费券两份数据不一致，绝不照搬另一版道具或价格，也不发布该覆盖文件。
触控入口 TouchController.dispatch 对一帧只读一次 action/count/index/time，先验完整指针集合再更新移动。历史 MOVE 与当前快照各算一帧；Windows JVM/JNI 重演的速度不是 Android 设备测得的速度。
economy-sources --write-market-inputs 会先核对六份原版与实际运行公式。若列出不同文件就没有产出市场输入；请保留两份真实来源，不把同一基线的另一份副本当作运行版本。一般的只读来源统计不需要 Lua。
economy-sources 拆解材料先用父表整数主键定位，再核对原文本和文件名；例如 01 不等于物理行 1 的登记字符串。此统计核对哪些商品有可靠来源，不是物价收敛证明。
SBF4 的严格拒收定位只保留仍在遍历的祖先；命中采样节点才生成路径。路径里的下标始终是同父全部孩子的一基序号，不能改作同名元素编号，也不代表对应字段允许编码。
命令行单文件拒收会指出首个源节点的路径和声明类型，不打印原始数值。ExpTable 的125–150级以 uint32 声明却超范围；游戏经验库的64位正确数值不能证明可把原 SBF4 字段改型。严格退出并保留已有输出。
单遍同路径字段解析已用默认两名 worker 对全部 4,653 份原件回读；与旧版逐文件清单完全一致（4,125 已验证、6 明文、522 拒收）。严格全库仍退出 1，不发布半套覆盖，计时不与不同 worker 数混报。
全库 --jobs 1 原件共 4,653 份，4,125 已回读、6 份保留明文、522 份严格拒收，所以不发布覆盖。新版同路径字段推断只走一次树；类型冲突、不同类和未具名祖先仍不能补类型。两个房间字幕的耗时与几何轨迹另测；减少尖峰次数不等于 0/288。
单进程全库验收仍逐文件核对磁盘产物、原 XML 和拒收清单：CLI 退出非零不能发布覆盖。不要把缩小样本上的编译提速当作 4,653 份原件都已编译通过。
完整 SBF4 编译显式用 --jobs 1 时在本进程逐份处理；默认 --jobs 2 仍用有界队列。两条路径都要落盘独立回读，任一异常绝不发布半套覆盖。
只读 SBF4 审计对保留明文的索引逐字节完整解析，但不建无用元素树。规则、错误与编译回读保持一致；地图工具需要实际节点时仍读取整棵树。
字幕布局优化要分开核对坐标与长尾时间：本次 384 种布局和 192 种边界坐标完全相同，但三组原生 288 帧实测仍有尖峰，内部网格快捷路径没有进入正式源码。
性能面板每个显示值只复用自身上一次数字格式化结果，采样、时钟、绘制和小数位保持不变。用真实 Edge 的三档同像素输出和 20 秒 P95 分开核对。
地图时段输入只能有一个明确的阶段、分区、地图、日期和时钟字段。重复相冲或字段类型不符，不生成看似正常的报告；上一份报告本来就禁止覆盖。
数字图集 Text.format 每次替换当前值与角标，公共批处理仍逐个展开原始数字。字幕排布的尖峰单独测量，不用字形批处理验证冒充其计时。
MapRenderTimeInfo 的根表、地块、条件和星期必须是原件声明的数组；声明为空和根本缺表不是同一件事。不要把邻表或漏项发布成正常空日历。
地图变体的每一项星期都必须是原始 wstring 与合法星期名；不能跳过错类型的某一天后把其余几天当完整条件发布。正确时段顺序、重复和边界未经确认的标识保持不变。
codex-map-render --database-dir 只读 DBList 与登记的地图时段 XML，不碰地图本体。数据库目录无法说明资源包是否含有某个地图，故输出 null 而非 false；旧归档模式按其真实成员清单报告。
garden-codex 和 pet-expedition 可直接传 --database-dir 指向原版 Common/Database，不必打包。旧归档仍须 --archive 和独立 --expect-archive-sha256。种植图鉴、原表魅力和远征时钟都不等于角色实际持有或领取奖励。
kritika_ctl.py codex-npcs --database-dir ... --output ... 要求唯一 DatabaseList，记录输入字节含损坏注册表的摘要；p18_npc_codex_smoke.py --database-dir ... 用独立 XPath 逐行核对已发布 SQLite，再用 Java 读代表怪物。旧 --archive 接口仍须配套其摘要，两种输入不可混用。

### SBF4：保留明文的清单不必先建整树
compile_sbf4.py 和 sbf4_roundtrip_verify.py 对六个必须保留的 XML 都从首到尾验证编码、语法与结尾；纯验证不构建用不到的元素树。真正要访问元素的调用仍用 plain_document。原始 XML 哈希、坏文档错误位置与所有二进制编译规则保持原样。

### 任务图：循环统计与精确修复
p18_quest_cycles 只为实际有边的任务建立邻接数据，计算强连通分量时直接累计结果。heal-quest-cache 按四张表的行集合比较规范索引与损坏副本；只把修复输出写入新文件，规范索引和损坏副本都保持原样。任务图报告的可达是结构可达，不等于角色当前可接取。

### 独立任务原表核验不保留全部 XML 树
p18_quest_xml_proof.py 按清单中中文表优先、同优先级稳定顺序逐文件读取。每个任务只留下它的来源、等级、AND/OR 前置和道具需求，等所有目录读完再标注道具是否在表中。核查仍从原始 XML 推导，与 Java 的源表读取和 SQLite 索引独立。
