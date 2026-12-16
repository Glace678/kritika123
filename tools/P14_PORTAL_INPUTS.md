# 过门预热：从不可变地图到逐关回放

没有压缩地图目录时，旧的 `preload` 流程不变。这里的目录仅用于离线检查，不是原游戏补丁。
压缩目录、原始清单、素材、事件记录和缓存全部放在仓库外。不要把游戏内容提交到 Git。

## 地图来源

在既有 `python3 -B -m kritika_client_toolkit preload` 参数后同时添加
`--map-depot "$DEPOT" --map-proof "$SELECTION_SHA"`。保留生成预览时的完整 `--inventory`，
不可用截取后的清单代替。缓存构建与后续复核必须传同一组输入。压缩地图需要 python-zstandard
（本轮使用 0.25.0）；选择 LZ4 构建时还需可用的 LZ4 库。

目录内的 `selection.jsonl` 每行一个对象。记录文件的 SHA-256 在生成时独立保存，作为上述
`SELECTION_SHA`；不可在内容变化后盲目重算作为信任依据。必需字段如下：

| 字段 | 来源 |
| --- | --- |
| logical | 清单去掉资源根后，使用小写、正斜线的 maps/… .exportedmap 规范键 |
| source / bytes / sha256 | 原归档清单的完整路径、原始字节数、原内容 SHA-256 |
| local | refs/ 加上 64 位原内容十六进制摘要，后缀 .zst |
| stored / storage_sha256 | 独立压缩帧的字节数及 SHA-256 |

每张图是一帧含校验和、含原始长度、无外部字典的 Zstandard 数据。原长至多 64 MiB，压缩后至多
68 MiB。读入时核实压缩帧、窗口、原图内容与清单，拒绝重复资源键和符号链接。与 `--resource`
已有地图重名会失败，不能借此覆盖现有文件。目标目录至少要能容纳实测包体和保留空间。

## 复核与交接

1. 运行 `python3 -B tools/test_zenith_map_depot.py` 与
   `python3 -B tools/test_zenith_portal_provenance.py`。先固定服务端门表摘要，再用
   `--portal-table "$TABLE" --portal-sha256 "$TABLE_SHA" --portal-audit --report "$AUDIT"`
   做全量静态复核。缺键或演员未解析时保留原始 JSON，即使退出码为 1。
2. 只读交叉检查服务端表、预览、角色索引、SDB、场景 XML 和素材清单：

```sh
python3 -B tools/zenith_portal_provenance.py --preview "$PREVIEW" --handoff "$GRAPH" \
  --actors "$ACTORS" --xml "$DATABASE" --sdb "$SDB" --table "$TABLE" --audit "$AUDIT" \
  --inventory "$INVENTORY" > sources.json
```

3. 不可把空网格、重复分隔符或缺失的精确 NPC 引用猜成合法替代项。有未解析方向时上一步返回 1，
   XML 解析不完整时返回 2。报告只分析数据，不证明引擎显示或隐藏了某个演员。
4. 用 `tools/zenith_portal_scenarios.py` 生成控制组，再把 `--portal-audit` 替换为
   `--portal-events "$EVENTS"`，依生成顺序逐个加上 `--exercise`，每轮保存全新报告。
   服务端配套工具 `zenith_portal_replay_evidence.py` 要求三轮完整分批的报告，
   见服务端 `tools/P14_PORTAL_REPLAY.md`。不要把受控过门比例换算为原游戏首帧耗时。
