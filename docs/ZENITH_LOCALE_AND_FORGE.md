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

## 何时应拒绝换字库

先按上文得到 DICT 和 UI。PRIMARY 与 GLOBAL 分别指同版的中文、国际字体文件；
PREVIEW 必须是输入目录之外尚不存在的临时目录。输出只在预览树中改两行映射，不复制字体。

```sh
python3 -B -m kritika_client_toolkit localization-flash --dictionary "$DICT" --ui-swf "$UI" \
    --font-library "$PRIMARY" --font-library "$GLOBAL" --measure-outlines
python3 -B -m kritika_client_toolkit localization-typography --dictionary "$DICT" \
    --primary-font "$PRIMARY" --global-font "$GLOBAL" --new-root "$PREVIEW"
```

1. 先看 `outlines.py`。把轮廓的有向面积乘六，用整数直接积分直线和二次曲线。
   有码位不等于有墨迹，有墨迹也不等于小字号清晰。关闭该选项后保留旧报告格式。
2. 三次独立运行中，除去空白共检查 3,974 种字符。FZZhunYuan-M02 检出 3,969 种有效轮廓；
   U+2022、U+25B6、U+25C1、U+2661、U+2665 共 51 次用到的符号未通过。没有发现缺失的汉字。
   Noto Sans CJKT Medium 为 3,974/3,974。原字面方框并未改写，故命令仍返回 1。
3. 再看 `typography.py`。暂不对 51,897 个格式化或空词条、107 个度量不全的词条猜测字宽。
   其余 241,490 条中，换库后 60,224 条变宽，1,041 条增幅超过 10%，168 条超过 25%。
   第 99 百分位约 +6.93%，最大约 +62.22%。这只比较字形前进量，不是排版、换行或截图。
4. 三次 Java 读回 293,494 个值均一致，但还要在真实 UI 观察字库加载、回退及小控件裁切。
   在此之前不可将预览映射当作默认配置，也不能宣布中文化验收通过。

## 十万件实测与复核边界

本轮固定隔离服务构建 SHA-256：
`af90841b4be0a4195eb2fd79fb07136540e9d25a08a2991cd15232b9a51cb086`。
用后续版本的回放工具交叉核验同一批记录，不将它误称为后续版本重新做的十万次实验。

| 量 | 实测 | 精确概率模型 |
| --- | ---: | ---: |
| 到达 +15 的装备 | 100,000 / 100,000 | 单件最多消耗 77 石 |
| 单件平均强化石 | 50.78098 | 50.79883 |
| 单件平均金币 | 35,463.94915 | 35,480.8713 |
| 最长连败 P99：有保底 / 等均值无保底 | 17 / 56 | 17 / 57 |
| 相对降幅 | 69.6429% | 70.1754% |

100 批共 5,078,098 次强化尝试、49,281,880 项校验。独立复核逐次重算，没有丢件。
GV-65 的这项数值高于 60% 门槛；不代表其他门禁、实机交互或整个经济系统已经通过。

- 汇总 SHA-256：`c8c1a0184d09af1dcf78c88c9b5032a0210142ced26ae41db0b7a7a0118c92eb`
- 独立复核 SHA-256：`6ad324f73053ea8a468a46ed977db099de012358f8b044307492b38826739bc8`

### 原始词库中的显式几何符号

`localization-flash` 默认仍使用同一份 JSON 和退出规则。传入
`--author-symbol-sources "$ORIGINAL_CN" "$ORIGINAL_KO"` 可额外核对
候选词库中含 U+25A1 的词条。两个参数是同版原始简中、原始韩文字典，
按该顺序传入；只接受此版的固定 SHA-256。报告不含词条键或原文。

`sameKeySameSymbols` 要求候选键存在于原始简中且整条值逐字相同，
原始韩文同键的几何符号序列也须保留相同顺序和重复。缺简中键、
改动简中值、缺韩文键、符号序列不符分别计数，近似键或变体不抵销。
此项不改变 `explicitBoxRows`，也不能说明实机显示正常或出现缺字方框。
