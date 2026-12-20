# 录下九十秒练习，复演后再计分

这是本地双人训练功能。命令使用已由你核实来源的 Java 21 服务端 JAR 及本机编译的物理库。
它不会连接账号或写入角色存档。线上观战和主城大屏不在这段回放工具的覆盖范围。

## 从命令行开始

在仓库根目录设置 `LIB`、`JAR` 为你自己构建的文件名。下列输出路径必须全新。

```sh
python3 tools/zenith_physics.py duel --library "$LIB" --judge-jar "$JAR" \
  --input inputs.json --save-tape first.zdl --output first.json
python3 tools/zenith_physics.py duel --library "$LIB" --judge-jar "$JAR" \
  --watch-tape first.zdl --output repeat.json
python3 tools/zenith_physics.py duel --library "$LIB" --judge-jar "$JAR" \
  --prior-tape first.zdl --input next.json --save-tape second.zdl --output standings.json
```

- `inputs.json`：`uids` 为两个不同的正整数席位号（不超过有符号 64 位上限）；
  `frames` 为 5400 对整数，按每秒 60 帧排列。每对包含左、右席动作字。
- 用 `tools/zenith_physics_duel.py` 的 `controls(x, z, buttons, rtt_ms, interpolation_ms)`
  构造动作字。两个方向各取 -1、0 或 1，按键位为技能 1、闪避 2、格挡 4、爆气 8；
  往返时间在 0 至 2000 毫秒之间，插值延时在 0 至 100 毫秒之间。
- `corrections` 可选。每个元素含生效帧 `after`、被改帧 `tick`、席位 `uid` 与新动作 `input`。
  帧号从 1 开始，只可改当前帧及前九帧。录像保留修订后的逐帧输入，不是迟到事件的原始日志。
- 用 `--prior-tape` 依顺序重复传入之前各场，最多 255 场。裁判每次从头复算；
  在同一份历史中，帧摘要完全相同的场次不能重复记分。末帧生命较多方取胜，平局各记半分。
  `practice.games` 为每期结果，`practice.standings` 按分数降序列出最后一次出场状态。
  不传旧录像就是新的练习序列。两次回放要比较的字段是逐帧摘要、终态及 `practice`，不是请求文本摘要。

## 用两只本地手柄录完整一局

连接两只不同的 SDL 控制器，并保持窗口有焦点。席位号只是本地练习别名，不是游戏账号。
`seats.json` 用普通手柄配置的 `uids` 和 `skills`；`right.json` 是第二席的 16 个本地动作 ID。
两个输出路径都必须全新。`LIB` 和 `JAR` 分别指此前核验的本机物理库和 Java 21 服务端构建产物。

```sh
python3 -m kritika_client_toolkit pad --library "$LIB" --profile seats.json \
  --device 0 --opponent-device 1 --opponent-bindings right.json --arena \
  --ticks 5400 --judge-jar "$JAR" --save-tape local.zdl --output local.json
```

完成 5,400 个真实练习帧、且 Java 对完整帧摘要核对一致后才生成录像与本地练习结果。
失焦、关闭、手柄脱落或帧数不完整时，不生成录像或分数。不录赛时普通练习仍最多 3,600 帧。
`--arena` 只是可选的本地画面，不开网络；录像可用上面的 `--watch-tape` 独立回读。

## 文件格式与上限

`ZDL1` 头部为大端序标识、两个 64 位席位号、32 位帧数与 32 字节校验摘要，共 56 字节。
负载把每席的按键方向、往返时间低字节与高字节、插值延时分别拆成四列后以 zlib 无损压缩。
摘要对应全部 5400 个最终帧，不是签名。若更换物理实现导致任意一帧改变，旧录像不能静默记分。

在同一台机器上复跑合成练习、拒绝对照和高熵反例：

```sh
python3 tools/zenith_physics_tests/practice_check.py --library "$LIB" --jar "$JAR" --out exercise
```

三轮独立练习测试各有三局，录像分别为 897、13226、13280 字节。后两局各有 262 次九帧迟到修订。
原生回放、Java 重算与原始终态一致；独立 70 位十进制 Glicko-2 对照的最大绝对误差约 2.28×10⁻¹³。
另以两边静止验证平局、仅右席出招验证反向胜负。截断、重复、未完赛、重复写入和错摘要均被拒绝。
高熵反例占 38199 字节，解包后原样逐字复原，尺寸判定明确为未达标。
以上是 Linux 离线合成输入测试，延时也是模拟数据，不代表实机、人类输入分布或真网表现。

不能对所有合法输入无条件承诺小于 18 KiB。每次双轴、按键和两个延时字段独立选择时，
一席每帧有 9 × 16 × 2001 × 101 种可能。按 10800 个独立样本计，仅区分这些组合就需要
至少约 33473 字节的定长码空间。工具如实输出 `practice.tape.under_18_kib`；
超限时完整保留，不删帧、不截断、不改变输入精度。

## 本地实时双焦点与伤害数字

普通 `--arena` 默认仍使用等距画面。显式另加 `--camera-scene camera.json` 和
`--camera-scene-sha256 "$CAMERA_SHA256"`，可载入你创作并核过摘要的碰撞三角，
格式与 `physics duel-caption` 相同。只支持本机手柄窗口，不用于 `--input` 离线转换。

两席定位来自每个已接受帧的原生镜头投影。伤害数字须同时满足目标 HP 差额、施术席计分位、
全局计分数量，再交给原生 Coulomb 布局。镜头无可用解时不画两席或跳字，不补猜旧位置。
开启画面不修改物理、输入、倒带或分数。

Linux SDL2 的软件画面验证了两个虚拟控制器共 82 帧。t1 无跳字，t5 与 t53 各出现一次
600，t41 第一条已消失；两席的画面位置和镜位随原生轨迹移动。战斗帧摘要与无镜头基线
一致，未验证多跳字同时挤压、真实手柄、原版渲染或 Windows。
