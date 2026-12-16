# Linux 本地练习与大小写寻址

此入口只操作离线练习库和显式指定的资源副本，不是游戏启动器。不会连接游戏账号、注入按键、
改写游戏文件或直接驱动马达。先练习映射，再做逐帧对账，最后单独检查资源寻址。

## 五分钟跑通练习链

在客户端仓根使用 Python 3.10+、C++20、make 和 SDL 2.0.14 以上的 SDL2 版本。
虚拟控制器测试建议 SDL 2.32.4。只加载自己从当前版本构建的本地动态库。

```sh
set -eu
umask 077
out=$(mktemp -d ./pad-run.XXXXXXXX)
abs=$(cd "$out" && pwd -P)
entry=cross_platform_runtimes/linux/kritika-linux-practice.sh
make -C engine_physics_next ultra OUT="$abs"
lib="$abs/libkritika_physics_next.so"
python3 -B tools/test_zenith_pad_sdl.py --output "$out/events.json"
printf '%s\n' '{"uids":[347,673],"skills":[1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16]}' > "$out/local.json"
sh "$entry" pad --input "$out/events.json" --library "$lib" --profile "$out/local.json" --output "$out/trace.json"
python3 -B -m kritika_client_toolkit physics duel --library "$lib" --input "$out/trace.json" --output "$out/duel.json"
```

可在**专用交互进程**中把 `--input "$out/events.json"` 换成 `--device 0 --ticks 600`，使用第一个
已映射的 SDL 手柄，给 `--output` 一个未使用的文件名。独占本进程的事件泵，不抓取全局键盘或管理员权限。
这时会打开一个本进程的焦点窗口。丢失焦点、关窗、设备移除或重新映射时丢弃未消费动作，
不自动切换到其他手柄。窗口失焦期间模拟仍按空输入计时。重聚焦后，所有扳机、按键和摇杆须在
一整批输入结束时回中才重新允许动作。录像最长 3,600 帧，超过预算报错而非跳帧。无显示设备用上面的回放路径。

| 输入 | 本地手柄层 | 实际投影 |
|---|---|---|
| 左摇杆 | 径向死区 0.18、连续平滑，疾跑阈值 0.91/0.78 | 按朝向旋转后量化为练习室平面移动 |
| 右摇杆 / R3 | 平滑朝向、切换锁定另一席，目标失效则取消 | 影响移动朝向，没有额外瞄准字段 |
| X / Y / A / B | 普攻、挑空、跳跃、闪避 | 攻击/挑空用通用技能位；跳跃只保留请求；闪避独立 |
| 十字键 | 普通层的四个界面意图 | 仅记录，不接管桌面 |
| LT / RT | X、Y、A、B、上、右、下、左依次为 1–8 / 9–16 | 非空技能槽按序进入同一个通用技能位 |

扳机开阈值 19,660、关阈值 13,106。按下时锁定归属，释放不重算。双扳机重叠或同帧
换页间隙不发普通动作；完成换页后的新按下属于新页。重复按下不重复派发。
同帧多次请求每步只消费一个；取消、剩余、冲突和空位均留在报告里。练习回放字的坐标为
`x,z,y`，镜头和姿态展示才还原成 `x,y,z`，不能为修正显示而改动协议。

## 换用真实静态目录

先按服务端 `tools/P14_PAD_CATALOG.md` 构建并独立核验；设置 `CATALOG`、`PIN`
及只读 `RESOURCE`，需要 JDK 21 和该次配套的服务端 `SERVER_JAR`。示例中的职业和页号仅在目录实际存在时可用。

```sh
printf '%s\n' '{"uids":[347,673],"class_type":3,"page":2}' > "$out/class.json"
sh "$entry" pad --input "$out/events.json" --profile "$out/class.json" --library "$lib" \
  --catalog "$CATALOG" --catalog-sha256 "$PIN" --feedback-root "$RESOURCE" --output "$out/class-trace.json"
mkdir "$out/oracle"
javac -encoding UTF-8 -cp "$SERVER_JAR" -d "$out/oracle" tools/zenith_physics_tests/PracticeRecordingOracle.java
python3 -B tools/zenith_pad_compare.py --trace "$out/events.json" --catalog "$CATALOG" --catalog-sha256 "$PIN" \
  --java "$(command -v java)" --classes "$out/oracle" --jar "$SERVER_JAR" --library "$lib" \
  --feedback "$RESOURCE/Common/Database/GamepadInfo.xml" > "$out/compare.json"
```

每个职业每 16 个可绑定键一页；尾页不足的槽不回绕、不借用其他技能。脚本逐页独立运行 Java 和 C++，
核对各帧与尾帧，比较已触发槽和空位拒绝。反馈只由观察到的生命下降产生，与按键本身无关；
GamepadInfo 时长按秒解释，触感和设备时延需实机测量。

## 大小写查询与回归

在已通过原始文件逐项对账的独立热包上，取构建记录里的 `keys.txt` SHA-256 及
原始来源核验报告 `verified_cache.ordered_sha256`。不能从被测包临时算一个期望值。
完整打包与来源步骤见 [P14_PORTAL_INPUTS](../../tools/P14_PORTAL_INPUTS.md)。

```sh
for mode in upper alternating backslash; do
  sh "$entry" fold --cache "$CACHE" --keys-sha256 "$KEYS_PIN" --ordered-sha256 "$ORDERED_PIN" --spelling "$mode"
done
for name in pad pad_sequences pad_feedback pad_page pad_batch duel_axes linux_volume; do
  PYTHONPATH="$PWD:$PWD/tools" ZENITH_PRACTICE_LIB="$lib" python3 -B "tools/test_zenith_$name.py"
done
```

`fold` 对每个目录条目改写大小写或分隔符，经实际 CHD 取解码字节，核对唯一槽数、长度和有序哈希。
松散反馈表逐层按原文件名打开，大小写冲突、符号链接或非普通文件直接拒绝。
本层并没有接管 Wine 或其他进程的文件请求，也不能证明原游戏、渲染驱动、真实手柄或 32 个职业已正式通过。

对应 SDL2 结构：[输入事件](https://raw.githubusercontent.com/libsdl-org/SDL/release-2.32.4/include/SDL_events.h)、
[窗口状态](https://raw.githubusercontent.com/libsdl-org/SDL/release-2.32.4/include/SDL_video.h)。
