# 自有混音器：离线验证与可选的宿主注册

这里没有任何原版声库、预编译二进制或向游戏进程写入的操作。默认不加载、不注册。
从客户端仓库根目录执行。先使用自己信任的编译器构建，不要把未知动态库传给 `--library`。

## 用本机运行一组真实的回调测试

```sh
mkdir -p scratch-zenith
g++ -std=c++20 -O3 -ffp-contract=off -fno-rtti -fno-exceptions -fPIC -shared \
  -fvisibility=hidden zenith/audio/callback.cpp -o scratch-zenith/libp14mix.so
g++ -std=c++20 -O3 -ffp-contract=off -fno-builtin zenith/audio/callback.cpp \
  tools/zenith_audio_host.cpp -Wl,--wrap=malloc,--wrap=calloc,--wrap=realloc,--wrap=_Znwm,--wrap=_Znam \
  -o scratch-zenith/host
scratch-zenith/host
```

最后一步是 Linux x86-64 GNU 链接器下的测试程序。CSV 每行依次为模式编号、并发打击音数、
已链接目标的五种分配入口调用次数、累计输出能量、100 个独立 1024 帧块的墙钟纳秒数。
每次执行覆盖单声源、单撞击以及八个并行撞击。它不统计其他共享库或操作系统内部的分配。
程序先以真正的分配确认计数生效，再验证注册、旁通、格式错误静音、停流和事件队列容量。
Windows 交叉构建仅供有合法宿主的开发人员做静态 ABI 核查：

```sh
i686-w64-mingw32-g++ -std=c++20 -O3 -fno-exceptions -fno-rtti -ffp-contract=off -static -shared \
  -Wl,--major-os-version,4,--minor-os-version,0,--major-subsystem-version,4,--minor-subsystem-version,0 \
  zenith/audio/callback.cpp zenith/audio/mixer.def -o scratch-zenith/zenith_mix.dll
```

## 生成可以试听的文件

输入为 48 kHz、16 位、小端 PCM WAV。输出总是相同帧数的立体声新文件。在输入末尾预留静音，
否则传播延迟及两秒衰减会在输入结束时截断。失效输入、非法事件和超过八个声部均拒绝发布。

```sh
python3 -m kritika_client_toolkit audio source --library scratch-zenith/libp14mix.so \
  --events scene.json --input mono.wav --output headphones.wav
```

`scene.json` 示例：左侧 45°、距离 2 m、径向速度为零。方向向量顺序固定为前、左、上。

```json
[{"frame":0,"op":"scene","direction":[1,1,0],"meters":2,"speed":0}]
```

- `pass`：立体声旁通。有限输入保持原值。禁止使用事件。
- `source`：一条独立的单声道流。速度 m/s，负值接近。距离 0.25–90 m，速度 ±90 m/s。
- `music`：立体声输入，只支持 `{"frame":0,"op":"accent"}` 一类指令，用来试听节拍恢复。
- `impact`：立体声背景，加上通过上述场景传播的独立撞击声。支持 `scene`、`strike`、`route` 和 `accent`。

```json
[
  {"frame":0,"op":"strike","surface":"glass","combo":4,"breaking":true,"impulse":2},
  {"frame":4800,"op":"route","slot":"walk:water","length_ms":350,"combo":0,"breaking":false,"impulse":1}
]
```

`surface` 可为 body、armor、glass、ice、stone、water、wood、snow、grate、sand。
`impulse` 是混音器的正输入强度，不能超过 10000；预设是设计参数，并非实测游戏物体。
`route` 另需 `--sound` 指定自己本地的 SoundInfo.xml，通过已有 P9 Mixer 的最小间隔、
声部预算和增益路由。它触发这里的合成器，不读取声音资源，也不把风格预设当原游戏事件 ID。
事件以零起点样本帧递增，允许同一帧多条指令，控制队列最多 64 条。

## Linux 本机实时试听

要直接试听同一个原生混音，把 `--output headphones.wav` 换成 `--device default`。
确认系统输出音量后手动执行；这会出声，不会生成文件。`--device null` 通过真实 ALSA PCM 检查
写入和结束时排空，不会出声。播放需要系统已有 `libasound.so.2`。只接受这两个设备名，也不
自动打开设备。后续输入出错会丢弃尚未提交的队列；已经播放的片段无法撤回。如需先验证完整
素材再试听，先用原 `--output` 渲染。此工具只将原生三阶球谐／模态 DSP 的立体声结果交给声卡，
不是原版音频事件、FMOD 回调注册或 Win11 播放证明。

## 试听已确认的原创对练命中

`python3 -m kritika_client_toolkit duel-sound --clip OWNED.dlr --clip-sha256 SHA
--physics OWNED_PHYSICS.so --physics-sha256 SHA --mixer OWNED_MIXER.so --mixer-sha256 SHA --output NEW.wav`
只读取本人开局录制。原生复演核对每个 Score 位、对方 HP 降低量和累计命中数，
每个 60 Hz 命中时刻按 800 samples/tick 送入原混音器。打印的位置来自被击座位，
固定作者听位与距离比例仅是试听设计，材质是原创 body 合成；不推断真实材质、耳速或原游戏音效。
空间域是原混音器共享总线，后来命中会改变尚未结束的尾音；同帧多位置命中不作假定位，明确拒绝。
不选择 `--device` 不发声；可改用显式 `--device default|null`。此入口不访问原游戏、
网络、真实帐号或 FMOD，也不是 Windows 设备验证。

## 对接边界与测量解释

由宿主独占启停，先停流，再调用 `kz_start(mode,48000)`（编号顺序 0 pass、1 source、2 impact、
3 music）。宿主主动传入自己已经提供的双声道注册函数 `kz_attach(registrar)`，不能用于单声源模式。
Win32 注册方与回调均为 stdcall，自有 kz_* 导出为 cdecl。注销前必须等待所有音频线程结束当前读取，
再调用 `kz_stop()`，确认注销后才可释放代码。准实时控制是单生产者和单消费者，不能有第二个写者。
状态统计只在停流或显式串行调用间读取。独立 `kz_pcm` 与注册回调互斥。此路径不扫描或装载游戏模块。

方向使用三阶实球谐 16 项和球形头近似。三节方向 FIR 是设计曲线，不是个体耳廓脉冲响应。
声头旋转和动作事件需宿主提供；整段混合完成的声音不能还原为单个脚步声。
低通器为因果 SVF，不是离线前后向零相位处理。停止或开始声源没有自动填入的历史样本。
非旁通输出用平滑限幅保护。按
[ITU-R BS.1770-4 附件二](https://www.itu.int/dms_pubrec/itu-r/rec/bs/R-REC-BS.1770-4-201510-S!!PDF-E.pdf)
四相滤波器选取保守余量，本模块不代替全库响度审计。
没有实际 FMOD、源游戏音频、Windows 真机或听者定位实测时，不能据此宣称 GV-68、113、114 通过。

## 转台标定与传播时差

距离参数指控制消息到达时发射端的位置，径向速度向远为正。匀速时，发声时刻 tₑ 和接收时刻 t
满足 c(t−tₑ)=r₀+v·tₑ，故延迟为 (r₀+v·t)/(c+v)，实测音调应为源频率乘 c/(c+v)。
对接近听者的声音，最近外插到 0.25 m；对远离的声音，在环形缓存到达上限前冻结。
这不是绕过耳侧的完整运动轨迹；转向、穿过听者或轨迹更新需宿主重新发送控制事件。

每耳 24 点拉格朗日延迟在控制更新时按 1,024 个相位区间线性内插。
数据在 32,768 点环中倒序进入，末尾另镜像开头的 23 个点，供跨界连续内积读取。
程序初始化时生成的只读系数不会在混音回调内扩容。该实现没有额外的超声抗混叠重采样器。

装有 NumPy 的 Python 3 环境中，从仓库根目录运行下列命令，输出目录须不存在。

```sh
python3 tools/zenith_audio_spatial.py --library scratch-zenith/libp14mix.so --output scratch-zenith/orbit
```

观测被保存在 receipt.json 与 curves.npz。测试包括水平圆周 361 个整度位置及 721 个偏移位置、
五个高频带、13 种匀速载频、两极端距离和 11 万帧过环。实测互相关时差对照折入前半球的
Woodworth 解析值；强度差分别对照几何头影设计曲线和带耳廓项的独立频域计算。
方位估计只用已知脉冲、固定距离和双耳频谱，不能当作陌生声音、人耳或真实 FMOD 的成绩。

## 16 个实球谐分量的独立积分对账

方向采用 ACN 顺序，基函数按球面面积积分归一化。投影用 4 节点 Gauss–Legendre 纬向积分与
8 个等间隔方位角，权重从球面平均还原至立体角。这与只令零阶常量为 1 的归一化不同。
核验使用**另一套**节点和公式，不复用投影时的求积规则或生产多项式。

```sh
g++ -std=c++20 -O3 -ffp-contract=off -Wall -Wextra -Werror \
  tools/zenith_audio_basis.cpp -o scratch-zenith/basis-probe
python3 tools/zenith_audio_basis.py --probe scratch-zenith/basis-probe --output scratch-zenith/basis
```

原生探针逐点调用实际空间化方向配置，导出 16 个基函数、双耳各 4 个抽头及首达时差。
Python 独立递推缔合勒让德函数和方向响应，在 4,096 个 Fibonacci 点上用 4π/N 累积
完整的 16×16 Gram 矩阵。额外 6 根坐标轴只用于分量和方向约定核验，不参与积分。
对角和非对角最大残差均须小于 0.0001；错误的常量项即使满足非对角项要求，也会被拒绝。
输出目录须不存在。保留 receipt.json 和 basis.npz，不能把这项积分检查等同于听者定位实测。

本机 Linux 双席练习可与原有三项显式音频参数一起加
`tools/zenith_physics.py pad --audio-spatial-pair`。它要求同一自编
`libp14mix.so` 的两个增量符号 `kz_start_pair` / `kz_strike_at`，
不用于旧宿主回调或 FMOD。每个被命中席保留独立的延迟和双耳滤波，从
有效实况镜头或明确固定的 +Z 作者观察位取方向；只消费原生 Score、
HP 变化和计分总量均一致的命中。最终汇合 48 kHz PCM，仍限制 SDL
待播放的队列不超过 100 ms。不会重建真实听者、扬声设备或游戏原生声场。

### 用同一实况镜头计算双源


同帧多路命中必用同一观察坐标系：都能从同一个有效实时镜头取方向，
才整组用该镜头；否则整组用原明确固定作者观察位，不混用坐标。
真实 SHA 绑定作者镜头和两个虚拟 SDL 手柄同帧普通实击，程序读取
两路实际方向，与独立坐标换算完全一致，混音峰值队列 4,352 字节。
实际运行没有自然触发单路方向缺失，因此固定观察位整组回退只做了
源码核对。未使用原版 FMOD、实体扬声器或 Windows。

## Phase 18：自有单声源声学与触觉

增加 `kz_p18_mesh/scene/intensity/read`；新 32 位 API 使用 stdcall，旧 ABI 保持。见[三平台构建、信号和有限范围](../../docs/PHASE18_ACOUSTIC_ROOM.md)。

## Windows 原生 16 声道离线输出（Phase 22）

kz_start(16, 48000) 选择三阶 ACN/SN3D。在一个线程串行调用 kz_scene(front, left, up, meters, radialSpeed) 放置声源，调用 kz_pcm(input, output, frames, -16)，最后 kz_stop()。输入是 frames 个单声道 float；输出必须是完全不重叠、至少 16 × frames 个 float 的交错缓冲区。没有显式选择新模式与 -16，旧版双耳 ABI 不会向立体声缓冲区写入 16 声道。ACN 不是 16 扬声器布局；真实音箱需要对应布局的解码器。

Windows 构建现也导出 kz_p18_mesh、kz_p18_scene、kz_p18_intensity、kz_p18_read，供同一所有者在配置/离线阶段串行使用。win22_native_build.py、win22_hoa16_witness.py、win22_acoustic_witness.py 分别构建 DLL、独立回读 16 声道 WAV、测量八个校准声场。软件输出不代表商业游戏音频总线或实体声卡验收。

### 自有 48 kHz 回调与静音审计
同一程序编译 l167_rt_audit_probe.cpp 和 callback.cpp。默认运行单生产者/单消费者回调与浮点输出检查；加 --decay 单独跑静音后 400 个块、三个滤波状态和 x86 MXCSR 保存检查。没有 MXCSR 的目标如实输出 null。用 -O3 -ffp-contract=off -fno-builtin，Windows x64 MinGW 可加 -Wl,--stack,16777216。
普通构建的 callback_allocations 是 null，不是“零分配”。GNU 链接器构建另加 -DL167_WRAP_ALLOC，再用 --wrap 包住 malloc、calloc、realloc 和本平台两个 C++ 分配符号（MinGW x86 为 _Znwj 与 _Znaj，x64 为 _Znwy 与 _Znay，ELF x86-64 常见为 _Znwm 与 _Znam）。五条独立阳性对照必须全通过才报告回调计数。数据来自离线合成测试信号，不代表实体声卡或原版游戏。

原生 C/C++ 宿主应直接包含 mixer_api.h，不另抄声明。Win32 的 PCM 注册回调和四个 kz_p18_* 房间入口必须是 stdcall，其他控制入口保留原有 C 调用约定。两个平台的 DLL 都按 mixer.def 导出相同的十六个公开名称；程序指针、导入库和运行库必须与宿主位数一致。
