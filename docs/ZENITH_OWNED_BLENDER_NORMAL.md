# 首方 Blender 切线空间法线贴图

## 用途

原有作者模型导出继续支持无贴图或原色贴图模式。Blender 4.3.2 入口
`tools/zenith_blender_asset.py` 现在可以额外接收 `--normal PATH` 和
`--normal-sha256 HEX`，以已烘焙的 PNG 定义现有 UV 上的切线空间法线。
这个开关不修改游戏运行时，也不猜测原版材质或原始贴图。

## 走过的生产路径

贴图按 Non-Color 读取并随项目打包，通过切线空间 Normal Map 节点进入
Principled 的 Normal 插口。GLB 检查各图元使用了内嵌的法线贴图，
重导比较同源顶点及 UV，并校验重导贴图信号；原来的骨簇和顶点上限保留。

在软件 CPU 上用 Cycles 的 selected-to-active 烘焙，以作者斜面向低模
生成 16 × 16 像素切线图，随后实跑导出入口。2 面 4 点的 GLB 重新导入、
法线贴图信号与 UV 核验、以及重新打开含打包节点的 .blend 均通过。
烘焙是此次输入准备，不是生产入口自动烘焙；此次是静态网格，
不替代骨骼、商业原模型、渲染驱动或 Win11 真机验收。

## 批次导出

对 1 至 16 份首方资产可传 `--batch <清单路径>` 和 `--output <不存在的目录>`，
不要同传单资产选项。使用 Blender 的 `--python-exit-code 2` 令脚本异常反映到进程退出码。

```sh
blender --background --factory-startup --python-exit-code 2 \
  --python tools/zenith_blender_asset.py -- --batch "$MANIFEST" --output "$FRESH_DIR"
```

清单顶层为 JSON 数组。每项含唯一的英文数字 ID、必选 `mesh`、可选 `bind`、
`texture`、`normal`，各输入含相对清单的 `path` 与完整小写 `sha256`；
`preserve_volume` 可显式选 bool。保留独立导出及每资产回执，所有项成功后才出现
`batch-receipt.json`；没有总回执的目录可能不完整，不要投入使用。

在同一 Blender 4.3.2 进程实际批出并重导两份作者资产：66 根骨、66 面的资产
按 58/8 骨簇分批；另外一份 2 面静态资产带 1 张已烘法线图。
这不是商用模型批次，不是 Win11 或 D3D9 运行时验收。

### 在单资产入口实际烘焙法线

不传现成 `--normal` 时，可显式提供 `--bake-normal-from <作者静态高网格>`、
`--bake-normal-sha256 <高网格SHA>`、`--bake-size <分辨率>`、
`--bake-cage <笼距离>`。低网格仍需正常 `--mesh` 及其独立摘要，高低网格必须
在同一作者坐标系中。仅用于单资产的有 UV 静态网格，不将这些开关带进原批量命令。
Blender 的 Cycles CPU 实际计算 selected-to-active 切线空间法线，
然后用同一 Non-Color 输入导入 GLB 和 .blend 输出链。

本机 Blender 4.3.2 的实际作者 16×16 烘焙产生有倾角的法线信号；
低模 2 个三角形，GLB 内嵌贴图后重导通过，重新打开 .blend 确认同一信号。
未测批量烘焙、复杂遮挡或原版商业模型、D3D9/Win11。
