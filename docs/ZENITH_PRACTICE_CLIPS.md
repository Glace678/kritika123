# 私有训练片段跨端交接（hot15）

明确入口是本机自研客户端工具 `tools/zenith_physics.py duel` 与 `tools/zenith_physics.py replay`。这不是线上房间、助战或商业客户端插件。以冻结客户端物理源构建的本地库产生只读 DLR1 片段，然后在新进程播放。服务端核对端通过正式 JAR 的 DuelTimeline 从正确有序的练习输入重演，它只读取输入字，不接受客户端状态和片段检查点作为事实。

## 独立复跑

设置 `CLIENT` 为冻结客户端源码，`JAR` 为正式服务端 JAR，`JDK_BIN` 为 Temurin 21 的 bin 目录，`WORK` 为新建私有工作目录。以下为 Linux 命令；选择当前任务允许运行的一枚 CPU，并设置 `CPU`。构建和所有运行输出仅进入 WORK。

```sh
LIB="$WORK/libkritika_physics_next.so"
taskset -c "$CPU" make -j1 -C "$CLIENT/engine_physics_next" "OUT=$WORK" "$LIB"
taskset -c "$CPU" python3 -B "$CLIENT/tools/zenith_practice_handoff.py" \
  --client "$CLIENT" --server "$JAR" --jdk "$JDK_BIN" --library "$LIB" \
  --server-sha256 "$(sha256sum "$JAR" | cut -d ' ' -f 1)" \
  --library-sha256 "$(sha256sum "$LIB" | cut -d ' ' -f 1)" --output "$WORK/proof"
```

生成的 handoff.json 仅含基于合成练习的片段，可用原生本机命令重播：

```sh
python3 -B "$CLIENT/tools/zenith_physics.py" replay --library "$LIB" \
  --input "$WORK/proof/long/handoff.json" --output "$WORK/replayed.json"
```

记录和播放间无写入路径。CRC 用于发现意外损坏，不是签名或协作邀请授权。没有任何真实账号、存档、联网、交易、记录发布或奖励。错误席位测试只是本机合法席位边界的诊断。

## 结果和边界

实测源为 hot15 双仓及对应 gate15 正式 JAR。3 个脚本化练习，1190 帧全量核对、5 次历史修正，交换 743 个 304B 状态帧。最长 600 帧片段为 15,092B。客户端 clip 由其自己的生产 CLI 编码并播放，服务器只用原编译包的 DuelTimeline 与已有测试驱动。未知席位、超过九帧以及无法播放的截断片段均不产出结果。

原工具的 60Hz 双人时间轴与客户端录像是已存在的离线功能，正式包包含服务端组件并不代表它被在线 PvP 请求调用。0x5EEB 是已知角色显示消息，不能因此推断能创建同账号伙伴战斗实体；本验证不声明同账号助战、跨级好友同刷、登录协作或玩法达到 GV91、GV119。
