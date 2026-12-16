# 审计所有有向出口，不拿演练样本充作覆盖率

`python3 -m kritika_client_toolkit preload --portal-audit` 与 `P14_PORTAL_WARMUP.md` 的回放共用缓存、
资产交接表、门表和门表校验和。盘点模式不能带 `--exercise`、`--build-cache` 或 `--portal-events`。
先核对已存在的包，再逐项核对所有出口。新报告路径不得已有文件。

```sh
python3 -B tools/test_zenith_portal_audit.py
python3 -B -m kritika_client_toolkit preload --portal-audit \
  --sdb "$SDB" --preview-out "$PREVIEW" --handoff "$HANDOFF" --inventory "$INVENTORY" \
  --actors "$ACTORS" --class-xml "$CLASS_XML" --avatar 2 --resource "$SOURCE_ROOT" \
  --cache "$CHD" --portal-table "$TABLE" --portal-sha256 "$DIGEST" --report "$FRESH"
```

报告里的 `directed` 是 181 份 StageList 记录已声明的有向路由数。180 份静态预载计划覆盖它们；
还有一份没有可用预载计划也没有有向出口。**不能用这个数量替代全部 XML 关卡数。**
每个方向再分三层：目标地形在包内、已声明的所有键在包内、前两项满足且没有未绑定的首批对象。
按实际方向统计就绪率，估算补齐空间则按资源键去重。读取从缓存解码并与源件比对，不能只看目录清单。

首个 3,431 键缓存三轮实读：1,142 条路由均有静态计划；地形层可用 82 条，已知键齐备 79 条，
且对象绑定也完整 70 条。全部有向目标合计已知 2,348 种键，其中 2,032 个当时不在包内。
138 个方向仍有对象未绑定，涉及 103 个目标；其中 103 个方向缺默认模型，35 个方向缺首批对象声明。
多处理一个已有文件，不能让未声明的对象消失。若仍有缺口，`--portal-audit` 输出明细并返回 1。

扩大为 5,400 键后，三个进程各自解码并与源件比对 425,358,116 字节，压缩块文件为 224,867,319 字节。
按顺序核对的 SHA-256 是 `dbc10f926d81b87291c5515aaec0ed5fc4e6d565a548bd95c84396b0e9de3aa3`。
新增项主要是动作，不等于出口首次所需项。三轮的 82 / 79 / 70 结果**没有改变**，仍均退出 1。

16 关、40 个真实方向四套受控信号另测三轮。每轮各 80 次提前 150 ms 提示及 80 次无提前量或无提示对照。
提前提示时，3,417 键 / 3,431 键 / 5,400 键三套缓存中地形就绪次数分别为 138 / 239 / 238（各 240 次），
首批对象也齐备分别为 114 / 191 / 190。其余对照三组均为 0 / 240。
这组时序试验不能替代全路由静态覆盖、原生运行中的实际过门延时或玩家真实选择分布。
