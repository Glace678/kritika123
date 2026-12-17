# 中文词条与强化长链：五分钟定位指南

## 中文审校从哪一行开始

游戏工具包的 `localization-polish` 命令只向**尚不存在**的独立目录写出候选字典和统计。
它不修改资源包、安装目录或服务端数据库。输入必须是同一版本的原件，不接受对上轮输出再次打补丁。
以下命令从客户端仓库根目录执行。RESOURCE 是含 Common 的资源目录，DB 是静态 SDB 目录，
UI 是这版主界面文件，SERVER 是配套服务端源码根，OUT 与 REPORT 须分别是全新目录名和全新文件名。

```sh
python3 -B -m unittest discover -s kritika_client_toolkit/localization_polisher -t .
python3 -B -m kritika_client_toolkit localization-polish \
    --source "$RESOURCE/Common/Database/FontConfig_zh-Hans.txt" --new-root "$OUT" \
    --inline-xml --ui-swf "$UI"
```

检查 `counts.json` 和上一步退出码。仅当失败原因已核对、候选文件存在且仍在隔离区，才继续以下**诊断**。
没有清零就保留非零结果，禁止自动安装。界面检查只读静态标签，不执行脚本。

```sh
DICT="$OUT/Resource/Common/Database/FontConfig_zh-Hans.txt"
python3 -B -m kritika_client_toolkit localization-flash --dictionary "$DICT" --ui-swf "$UI"
python3 -B "$SERVER/tools/zenith_locale_crosscheck.py" --resource "$RESOURCE" \
    --database "$DB" --overlay "$DICT" --report "$REPORT"
```

- `catalog.py` 锁定原始行摘要和修改范围，保留换行、控制标记及参数。原字典 292,721 项中，
  120 项有审校改动。连续问号需要区分剧情隐藏信息与损坏的编码，不能编造未揭示的名字。
- `direct.py` 只为核实过的 XML 语言字段增加 688 个精确别名。启用界面参数后，
  `labels.py` 再补 48 个命名标签与 37 个直接引用，共 293,494 项。它不会改写动作脚本或斜线命令。
- 候选表仍有 36 行保留字面方框。静态扫描的 2,121 个不同界面键还有 33 个未直接命中。
  这些数字不代表 33 个可见故障。核对父键、动态拼接与运行时字体前，不把前缀猜成完整标签。
  可以逐次追加 `--font-library` 检查本机字库；覆盖字形不等于真实渲染成功。

## 强化长链为什么要复核两遍

固定同一版源码、JDK 21、Lua 5.1 和服务端 JAR。选取空的临时目录 BATCH 和新文件 VERIFY。
每批 1,000 件，从零到 +15，区间左闭右开。若分段运行，只补缺批；不同构建产物不混入同一目录。

```sh
campaign() {
    python3 -B tools/zenith_forge_campaign.py --server-repo "$SERVER" \
        --server-jar "$JAR" --lua "$LUA51" --output "$BATCH" "$@"
}
campaign --range 0 100
campaign --summarize
python3 -B tools/zenith_forge_corroborate.py --server-repo "$SERVER" \
    --campaign "$BATCH" --output "$VERIFY"
```

第一遍回读隔离服务的每次强化、物品标识与账本，比较每件装备最长连败的第 99 百分位。
第二遍独立编译 Java 回放器重算抽取顺序，并用整数网格和有理数重算逐级概率、连败上界与消耗上限。
无保底对照按相同长期成功率抽取，不能改成第一发概率。费用上限不代表玩家平均消耗。
协同测试参考服务端 `server-source/docs/ZENITH_FORGE.md`。本工具不是原生窗口、全服经济或真机性能验收。
