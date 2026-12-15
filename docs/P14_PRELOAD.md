# 用真实数据库检查关卡进图预热

这是离线检查和有界的本地缓存读回，不是替换安装包。产出的两份预览库必须配对使用，不得写回游戏目录。
请使用自己的离线文件；不要提交数据库、角色数据、场景、网格、贴图或未脱敏的日志。

## 五分钟看懂路径

1. 服务器先独立解码并核对 StageList 的原始关卡图。然后由 `tools/zenith_stage_asset_link.py`
   逐行验 SDBM、关卡 SHA、出生扇区、全图扇区集合和角色模型字段，给出脱离存档的资源键摘要。
2. 客户端 `tools/zenith_preload.py` 读取关卡、职业和空闲三张预加载表。出生扇区由 StageList 指定，
   不假定排第一；原字节顺序、任务条件、空字符串、难度字符串和未知槽不归一化。
   `preview/Preload.db` 保存开场行及职业、空闲记录，`later/Preload.db` 保存其余扇区。
   **验证方式是重建每个原始 BLOB 并逐字节比较**，不是要求两个新 SQLite 文件拼接等于原文件。
3. `tools/zenith_preload_ahead.py` 重验分层签名、SDB 与资产清单摘要，按真实地图键及
   NPC 模型键拼调度。可指定职业并核对 ClassList XML / SDB / 预热槽。未提供职业时不猜玩家。
4. 指定 `--actors` 时，还会查本地 ModelInfo → MeshInfo → Mesh，加上静态骨架和明确声明的动作。
   出生扇区全部候选波次前移以避免漏掉第一波，不表示它们已经被触发。仅由纹理引用推出的 DDS/TGA
   延后；非默认外观、动态部件表等不支持项单独列出。缺引用只报告，不从其他职业借。
5. 传入经验证的 CHD 热包和对应的只读资源根后，可对指定关卡消费队列。每组最多两个线程，
   同步组读完才读延后组。每次读回都与源文件重算 SHA 对比。任何缺位和依赖缺失都不能算成功；
   缺出生地图时直接拒绝。解析器与队列不是对原版渲染线程的计时器。

## 复跑

Python 3.11+。下面是 Bash 示例；路径参数应改成你自己的绝对路径。首次必须使用空输出位置。
`SDB` 指向含 StageList.db、NpcList.db、ClassList.db 的目录；`PRELOAD` 是单独的 Preload.db。
`DATABASE` 指含 ClassList.xml 的 Common/Database，`ACTORS` 是已展开的 AppleMain 根。
`INVENTORY` 表示同版 JSONL，每行至少有 `path` 和未压缩字节 `size`：
`{"path":"kritika_test/resource/AppleMain/Maps/Example.exportedmap","size":123}`。
该行只是格式例子。大小写折叠后有重名的键会被记为不确定。不要混用不同版本的清单。

服务端仓库根目录，先准备由同版 `zenith_stages_verify.py` 产生的 `GRAPHS` 目录
（含 `native-graphs.json` 和 `native-graphs/`），再从其生成交接记录：

```bash
python3 -B tools/test_zenith_stage_asset_link.py
python3 -B tools/zenith_stage_asset_link.py --sdb "$SDB" --graphs "$GRAPHS" --output "$HANDOFF"
```

客户端仓库根目录：

```bash
python3 -B tools/test_zenith_preload.py
python3 -B tools/test_zenith_preload_schedule.py
python3 -B tools/test_zenith_preload_actors.py
for operation in compile verify; do
  python3 -B tools/zenith_preload.py "$operation" --source "$PRELOAD" --stages "$SDB/StageList.db" \
    --inventory "$INVENTORY" --preview-out "$PAIR" || exit 1
done
python3 -B tools/zenith_preload_ahead.py --sdb "$SDB" --handoff "$HANDOFF" --inventory "$INVENTORY" \
  --preview-out "$PAIR" --actors "$ACTORS" --avatar 2 --class-xml "$DATABASE" --report "$REPORT"
```

`--exercise Ep06Stage03 --resource "$LOCAL_RESOURCE" --cache "$FAST_CACHE"` 可以追加到最后一条命令。
`LOCAL_RESOURCE` 必须包含该热包所有键的实际源文件。报告是排他创建；复跑请给新文件名。
Linux 有 g++ 和 CPython 开发头时，可选 `python3 -B tools/zenith_crc_build.py --output "$NATIVE"`；
验证后把该输出目录与仓库根加入 `PYTHONPATH`，保留默认便携实现作为对照。
未装扩展、CPU 不支持 SSE4.2 或不满足安全条件时，不承诺硬件加速。

## 数字如何解释

- 本轮原库 85,006,336 B。180 个有预载的关卡共 863 个扇区；18 个出生扇区不是第一行。
  StageList 另有一关不在 Preload 中，保留缺项。分层后两个 SQLite 文件为 17,423,360 / 67,010,560 B。
- 逐关 BLOB 体积平均减少约 60.66%；可计算的 168 关仅按直接引用的已知资源量，平均少约 39.58%。
  两者与实际首帧阻塞字节不同，不能据此宣布达到 75%。不要用数据库页数或 CRC 耗时替代该指标。
- 如果 `entry_missing_documents` 非零，优先核对同版模型目录和别名；如果 `entry_unsupported`
  或 `entry_no_default_mesh` 非零，需要进一步核验部件表和当前装扮。程序不会凭名字替你生成外观。
  `unresolved_in_cache` 是热包未收录的请求数，不等于游戏内资源不存在。
- 只有包含真实装备、姿态、HUD、地图碰撞、渲染上传和第一帧时间线的同条件冷启动，
  才能判定首帧目标。当前工具不会替代、删除或重命名原版 Preload.db。

## 相机可单独预热地形，不能代替完整地图

镜头预览或演武镜头只需地表和另行提供的三角面时，可先生成私有的地形分包。
用只读的同版本地图目录作为输入，输出目录必须尚不存在且在输入目录之外。
下列示例使用可移植的未压缩模式；Linux 安装系统 liblz4 后可以显式选择 `--codec lz4`。

```sh
python3 tools/test_zenith_preload_ground.py
python3 tools/zenith_build_ground.py --maps "$MAPS" --output "$GROUND"
python3 tools/zenith_physics.py camera --library "$LIB" --input "$MOTION" \
  --ground-cache "$GROUND" --ground-key "$PAIR" --output "$CAMERA_OUT"
```

- `$PAIR` 为**本次可信编译**产生的 `ground.json` 中 `keys[相对路径]` 的完整字符串，
  即地图 SHA-256 和高度包 SHA-256 用冒号连接。先核对前者确实是目标地图，再将这对摘要固定到运行参数。
  不从不可信下载包中取摘要来证明包本身可信。密钥、玩家数据、地图和缓存均不进入版本库。
- `camera`、`shot`、带相机的 `duel` 都支持这两个参数；与 `--map` 互斥。
  原图路径仍是默认对照。任一摘要不匹配、非有限高度、坏尺寸、块校验失败都应报错，不回退到平地。
- 从原图的 SB4 往返校验开始，按 z 行 x 列读取 36 B 记录内末尾的 4 B 高度，保留原浮点位型。
  小端包头 `<8s32sIIff` 依次是版本、原图摘要、宽、高和两轴间距；之后是连续的二进制单精度样点。
  只读 CHD 缓存解包后，原生相机建立自己的场景；关闭映射后仍可工作。
- 这条路径**不提供**建筑物或人物的碰撞体、门、触发器、材质、水区、地形对角线的原生约定。
  正常入图队列仍要求真实 `.exportedmap`；不可从 `--exercise` 的未满足请求中扣掉整张地图。

### 分项复核（本地 Linux CPU，非 Windows 客户端）

- 1,042 条已验证地图路径，998 个不同图摘要，34,872,263 个样点（别名按路径计）。
  两轮独立清单定路径、网格、原图哈希和高度；其中 51 个保留文件（48 个不同原图）
  还重新走了原图解析，与分包的网格参数和样点逐字节对照。八张缺图不在覆盖之列。
- 高度分包输入 134,626,248 B，LZ4 或原存储的块文件 82,934,548 B，CHD 索引 32,320 B。
  每轮独立进程读完全部路径；每轮 8,336 次竖直射线和 8,336 次球扫掠，另做每图相机步进。
  射线相对本实现三角剖分的最大绝对误差约 6.26e-13。读包并解码单图的 P50 分别约
  0.777、0.649、0.714 毫秒，P99 约 5.851、3.995、5.489 毫秒；不含建立原生场景，未清系统页缓存。
- 在同一训练地图的合成锚点上，三轮命令行原图与缓存对照各自生成完全相同的输出：
  79 帧运镜、100 帧相机和 1,000 帧演武；演武逐帧对照先前的独立状态摘要。
  这些数字只说明自有镜头入口能复用预处理，不是 D3D9 加载、交互延迟或整局首帧达标证明。
