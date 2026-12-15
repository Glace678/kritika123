# 关卡扇区与地形预热

用于自有工具的离线相机、摄影轨道和练习回放。它回答的是“本扇区应该使用哪一份高度”，
而非“这里一定可以通过”。原件网格三角划分、模型碰撞、物体、水层及游戏内客户端渲染另验。

## 准备材料

- 本地只读静态目录 `SDB`：`StageList.db` 和 `NpcList.db`，不是玩家存档。
- 服务端用 `tools/zenith_stage_asset_link.py` 从同一份静态目录和逐行校验过的原生关卡图产出
  `HANDOFF`。图中的 `map` 标识是虚拟路径的 SHA-256，绝不是地图文件本身的 SHA-256。
- `INVENTORY` 是原件清单（JSONL），每张图须有 `path`、`sha256`、`roundtrip=true` 和
  `grid=[列数, 行数, dx, dz]`；虚拟根为 `kritika_test/resource/AppleMain/`。
- 用可信的受控构建记录分别固定交接图、原件清单和编译后 `ground.json` 的摘要。不要从
  未核实的索引里复制它自己声称的哈希。缓存只在本地使用，禁止随代码提交。
- 以下命令从客户端仓库根目录运行。`MAP_ROOT` 必须保留完整的 `Maps/...` 相对目录，
  `CACHE` 是尚不存在的专用目录，`INDEX` 是尚不存在的文件。使用 Python 3.11 或更高版本。

```sh
python3 -B tools/test_zenith_stage_ground.py
python3 -B tools/zenith_build_ground.py --maps "$MAP_ROOT" --output "$CACHE" --codec stored
python3 -B tools/zenith_stage_ground.py \
    --sdb "$SDB" --handoff "$HANDOFF" --handoff-sha256 "$HANDOFF_SHA" \
    --inventory "$INVENTORY" --inventory-sha256 "$INVENTORY_SHA" \
    --ground-cache "$CACHE" --catalog-sha256 "$CATALOG_SHA" --output "$INDEX"
```

另存上条成功命令给出的 `index_sha256` 为 `INDEX_SHA`。它绑定逐关起始扇区、每个扇区的原图、
高度包指纹及本次输入。全量建索引时若有任何未找到的源图、重复虚拟路径或数据库不一致则失败。

## 选择

```sh
python3 -B tools/zenith_physics.py camera --library "$NATIVE" --input "$CAMERA_INPUT" \
    --ground-cache "$CACHE" --stage-index "$INDEX" --stage-index-sha256 "$INDEX_SHA" \
    --stage "$STAGE"
```

- `--sector` 省略时按真实出生扇区选择，显式提供时严格匹配，不按字典首项猜测。关卡和扇区均区分大小写。
- `shot` 与 `duel` 保留各自协议输入，选区参数相同。与直接 `--map` 或 `--ground-key` 互斥。
- 换本地原件必须重新编译，不应把索引里的旧映射当成新版本证明。读取高度包时还会重新检查报文摘要、
  原图指纹、布局和浮点合法性。CLI 返回非零时不得使用输出。
