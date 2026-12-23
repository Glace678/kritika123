# Skinned GLB exporter for a separately installed viewer

No file in either pinned repository is named KritikaModelViewer. This adapter takes the viewer's **declared interchange**, not an undocumented binary layout. It does not replace a game executable or imply a native-reader certification.

After the viewer has exported a JSON object from legitimate local loose assets, run:

```powershell
python tools/p6_skeleton_anim_engine.py scene.json --glb reviewed.glb
```

`version: 1`; bones have a unique name, parent (-1 for a root), 16 column-major inverse-bind matrix entries and optional local translation, unit rotation (xyzw) and scale. Primitives contain triangle indices, positions, normals, local joint indices and four weights per vertex; each local palette maps up to 70 slots to the full skeleton. Channels have bone index, type (rotation/translation/scale), strictly ordered seconds and values. Specify "attachmentBones" and an optional "loop" flag to check links and seam continuity. See the executable legal fixture in `tools/test_p6_assets.py` for input/output details.

An optional `nativeMap` references exact old IEEE float spans and immutable input SHA-256s emitted by a separately verified reader. A new output directory is required; original game files are never written. Do not invent offsets for an unfamiliar native revision.

Standard: [Khronos glTF 2.0](https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html).


## R2 可独立加载的动态网格插件

将同目录的 kritika_skin_addon.py 与 kritika_skin_mesh.py 一起放入现有查看器插件目录，先在副本上显式启用，不覆盖原解析器。使用：

    import kritika_parser
    from kritika_skin_addon import install
    install(kritika_parser)
    mesh = kritika_parser.parse_mesh_bytes(data)
    glb = kritika_parser.export_glb(mesh, png_bytes)

只接管已声明的 FE126 动态布局；原实现继续处理 FE125 等。原生是 LE，索引按分隔符验证 16/32 位，权重绝对字节偏移可从 API 读取。用 --vertex-spans 获取全表偏移。每条记录只接受给定 type/version/reserved 与1–4权重；无非负有限的可靠权重或无法推得法线时不猜。有合法相邻三角形时，用其几何修复退化法线。

骨骼可读取已知 name/parent/matrix，未知尾不解释。若提供 .bone，可以把已知名称和父子关系挂入 GLB；原始矩阵坐标顺序与骨骼绑定块涵义仍未完全认证，默认文件明确标注为 identity bind 预览。仅当调用者能提供独立认证的两组列主序矩阵才写入实绑定，插件不伪造真实动画轨迹。每个图元分批不超70关节，保留 glTF 的全skin索引；可选嵌入 PNG 和原 UV1。README 原有中间表示动画工具继续工作。

在独立插件目录运行 python test_kritika_skin_addon.py；在完整仓库运行 python tools/test_p6_native_mesh.py。后者含381顶点布局精确夹具、全偏移、非法输入、复验字节、两次修复和真实 PNG GLB 内容。复审仍需用用户本地松散样本与现有查看器界面验证。

## Phase 14 本机网格观察室

运行 `python model_viewer_upgrade/p9_workshop.py`，在现有首页点「穹极网格观察室」。
Python 需要 NumPy、SciPy。查看器只绑定 127.0.0.1，不要求登录或上传网站。

- 打开本机已有的 FE126 网格，看原始与曲率细分的 A/B 及 Oct16 描边。使用同一坐标框，不改源文件。
- 「离线镜头与染色」提供薄透镜和 UV 三带 Oklab。预览带不是原作材质分区，镜头不是游戏原生镜头。
- 「原件动作定格」读取含合格机主描述、同代骨骼和动画的本地 ZIP，按帧号定格。只在进程内存短期暂存。
- 「方向距离场」演示 24 帧原创程序脸部；精确 EDT 与周期插值不代表原游戏角色贴图。

```text
python tools/zenith_mesh_compile.py --mesh <fe126.mesh> --output <新私有目录>
python tools/zenith_mesh_oracle.py --seed 140057 --output <新收据.json>
python tools/zenith_mesh_contract.py
```

ZIP 输入可加 `--member <归档内已明确的 .mesh 成员名>`。仅私用时加 `--intermediate`
生成供 Blender 读取的私有 NPZ；不要提交含用户原资源的网格、中间件或图像。
LOD 若低于 UV 接缝、材质及硬棱全部保留时的拓扑面数下界，收据报告未达标。
尚未验证原生 D3D9、游戏格式再编码或原脸部材质；普通动作定格也不是表情认证。

用已授权归档直接定格动作时，在启动工坊时显式提供五项：

```text
python model_viewer_upgrade/p9_workshop.py --selection <selection.jsonl> --rig-reference <机主描述ZIP> --motion-mesh <网格名> --motion-bone <骨骼名> --motion-clip <动作名>
```

启动入口校验全部来源并只选三条匹配素材。网页不会接受、遍历或输出本地绝对路径。
默认「打开已授权归档动作」保持隐藏，不访问归档。

### 明示授权的原脸定格

已有独立校验的面部捕获清单时，可用下列选项替代三项 `--motion-*`：

```text
python model_viewer_upgrade/p9_workshop.py --selection <骨骼选择清单> --rig-reference <机主描述ZIP> --face-capture <面部选择清单>
```

同一个按钮会打开原脸，并明确标为「仅原脸」。只处理真脸权重需要的骨骼和父路径，任何相关非法轨道都拒绝；
不补造被排除的全身、武器或头发动画，也不开放无证的面部 DQS。
使用 `tools/zenith_mesh_face_probe.py` 可核对两个真实主 UV 图和骨骼闭包；
`tools/zenith_mesh_face_dds_proof.py` 只在内存用 Linux FFmpeg 解码实际主图的 L16 距离场。
输出只是私有数值摘要，两个主图不可替代完整脸图，不代表原阴影风格或游戏 D3D9。

`zenith_mesh_compile.py --conserve-volume` 是另选路径：只接受一个闭合、有向的索引网格。
它逐轮对保持固定点的余切 Taubin 输出做体积约束，不给开口上衣或存在 UV 顶点分裂的脸擅自补洞；
选项未启用时原光顺路径不变。这里的有向体积度量不能替代原路径 EO-05 半径漂移或游戏画质指标。


### 明示启用的原脸时域诊断照

按上面的授权原脸命令启动，再加 `--temporal-photo`。打开授权原脸、选当前帧，再到
「实际渲染链 · 实验」选择历史帧并点击「生成原脸时域诊断照」。相邻上一帧根据实际深度参与合成，
跳帧或 `-1` 显示切镜；取消「合成历史」可做当前帧对照。结果写入独立的本机画布，不改变主预览。
此入口使用 1000×640 的诊断颜色和本机 EGL；不接触原作材质，未声明硬件性能。

### 本机离线 8K 诊断定格（Phase 14）

`p9_workshop.py` 的 `--photo8k` 模式不启动 HTTP，也不要求显示器。
默认输出工坊自身的原创球体；`--photo-calibration` 选择原创斜边、重叠面和花色验收场景。
使用已授权的动作选择参数时可用 `--photo-frame N` 取对应帧，不修改输入或游戏目录。

```sh
python -B model_viewer_upgrade/p9_workshop.py --photo8k /existing/private/diagnostic.png
python -B tools/test_zenith_tiled_photo.py --work /existing/private --receipt /existing/private/8k.json
```

导出为 7680×4320 的 RGB PNG；几何按整帧投影，每像素独立评估同一全局坐标中的 2×2
覆盖与深度，先做盒式平均再量化。分块始终落在输出像素边界，没有被接缝截断的滤波足迹。
`--photo-tile` 和 `--photo-band` 只影响内存工作集，不改变视域。逐条带压缩 PNG，不驻留整帧。
目标必须是新文件，目标目录必须已存在并支持硬链接；确认整张 PNG 写完才排他发布。
现有 PNG 就算与目标名碰撞也完全不改。验证仅保留数字、哈希和测量回执，不保留图像。

这是 Linux CPU 软件工坊的诊断色，不是游戏原版材质、超分辨算法、镜头景深或时域历史。
原游戏 Windows 11 真机、完整授权动作摄影和命令行之外的编辑器接线需分别验证。

### 本机 8K 诊断快门

在现有工坊的「穹极网格观察室」按「导出 8K 诊断照」，处理完点击
「下载 8K PNG」。加载经验证的动作时使用最后核验的帧、LBS/DQS 和
原始/细分几何。没有经验证的动作时只渲染工坊自有示范球面（不导出
未知网格或游戏资产）。图片使用诊断色与固定离屏构图，不复刻预览
相机、光学材质、原生渲染或 Windows 画面。

快门仅在既有 127.0.0.1 控件运行。一次一个后台任务，不打开新端口，
不接收文件或磁盘路径。结果文件只在进程管理的临时目录内生成，完成
后只留一张至多 16 MiB 的短期内存结果；重新拍摄会替换旧下载。
原命令行 `--photo8k` 工作流不受影响。

复跑：`node tools/test_zenith_shutter_controls.js` 验证按钮和帧冻结；
`python -B tools/test_zenith_workshop_shutter.py` 验证真实 HTTP、生成
三个 7680 × 4320 PNG 和临时清理。Node 控件测试不等同真实浏览器。

可选真浏览器复跑（需要本机已验证的 Chromium、Playwright、NumPy 和
Pillow，不安装或联网索取浏览器）：

```sh
WORK="$(mktemp -d "$PWD/../zenith-browser.XXXXXX")"
TMPDIR="$WORK" OPENBLAS_NUM_THREADS=1 python -B tools/test_zenith_workshop_browser.py \
  --chromium /path/to/verified/chromium --work "$WORK"
```

此测试保持 Chromium 沙箱，点击真实工坊控件下载四张临时图：同帧
切换原始/细分，细分切换动画帧，同帧切换 LBS/DQS。使用同一自有
双关节网格，并校验细分快门与预览复用原始几何范围，不因换 LOD
重新居中或缩放。固定离屏镜头和诊断色仍有意与交互式预览不同。

## 本机物理接触记录

先用独立本机物理 CLI 的 scene-strike 生成 JSON，再在现有网格观察室打开「查看本地物理接触记录」。
页面只在内存读取选择的文件（最高 1 MiB）、以 WebGL2 绘制末帧碎片及命中帧关节姿态方向。
时间滑块仅复述真实帧事件；不会补造未记录的原柱、商业角色模型或碎片中间位姿。
既有网格、景深、染色和快门默认路径不变；这不是原版客户端或实服回放。

如需查看碎片运动，在 scene-strike 输入 JSON 顶层添加 "record_shards": true。
此选项每拍直接读取本机物理碎片的 XYZ 和四元数，最多 120 拍、每拍 20 块；
网格仍只写一次。下载后在记录页拖动时间滑块查看具体帧。关闭选项保持旧输出格式。
没有记录时不插值或虚构碎片，回到未命中的帧不会留下上一次的画面。

### 本地日照和夜灯预览
观察室的「离线日照与夜灯」可手动选一天中任一分钟，也可按现实 48 分钟一昼夜运行；后台挂起不累积计时漂移。开关关闭时精确回到原预览，诊断快门仍输出中性几何色而非原版游戏材质。
日间使用 [Preetham 等人 1999，第 3 节和附录 A.2](https://www.graphicon.ru/oldgr/library/siggraph/99/papers/preetham/preetham.pdf) 的 Perez 归一化天空亮度和色度。方向按一条固定纬度的示意太阳轨道计算。显示曝光、下地平线过渡和夜间预览灯是观察室配置，不是原游戏主城照度校准。不会覆盖游戏资产，也未实现实服同步、主城窗户/街灯、原版天气音频。

可在隔离 Linux 工作区用带 WebGL2 的 Chromium 和 Python Playwright 重放。候选与原快照须使用同一浏览器：

```bash
python -B tools/test_zenith_daylight.py <候选源码树> <先前源码树> <Chromium绝对路径> baseline
python -B tools/test_zenith_daylight.py <候选源码树> <先前源码树> <Chromium绝对路径>
```
首条输出关闭时的原版预览 PNG 哈希；第二条输出 1,440 分钟原始观测和三条真实 WebGL 路径的像素哈希。

## 双级联地面阴影预览

在网格观察室加载本机网格或保留自带样例，再在「双级联地面阴影预览」中开启显示。
当前网格的真实索引三角形分别写入近、远两级正交深度图；静态接收平面从实际深度
读取共享 HLSL PCSS。左图为近级，右图为远级。相机横纵移影响两级投影中心，接收面上的
检查点留在原世界位置。「吸附光空间纹素」默认开启；取消可直接对照闪烁。
改变光斜率应移动阴影。主画布与原默认路径不变。该预览不替换原版 D3D9 或地图。

### 可选摄影棚动作目录与补光

启动本机工坊时可用 `--expressions <本机 ActionExpressionInfo.xml>` 导入：
表内只有动作索引、语言键和动作 ID，没有骨骼、剪辑、时间线，也不会猜绑定。
若机主另有已核对的组合，可加 `--expression-bindings <本机审阅映射.json>`。
映射必须含同一表的完整 `source_sha256` 和 `bindings` 数组；每项填
`action_id` 与该动作真实 `clip_sha256`，均与实际载入剪辑的独立证据对应。
只有验证过的 ZIP 或归档剪辑摘要实际命中才可选，最多记两条当前预览剪辑；
其余动作显示为不可播放。选中后可逐帧定格，再调整三盏补光和离线日照。
三灯默认关闭，不改变基线；功能只在本机 Workshop，不是原游戏资源映射或 Win11。

### 获准原网格的脸部材质与有样式快照

如拥有网格、骨骼、剪辑及对应原网格的 UV 裁切，可以在命令行选择本机配置：
`python3 model_viewer_upgrade/p9_workshop.py --expressions <动作表.xml> --expression-bindings <动作剪辑清单.json> --face-material <本机材质许可.json>`。
启动后进入 `/zenith`，打开相符的 FE126 动作包，选择「原始」网格和 LBS，再打开「授权原网格的脸部 SDF」。
不带这些选项、把配置塞进 ZIP、换剪辑、切换 DQS 或选择细分网格都不会把脸部材质套进现有模型。

本机许可中的 `kind` 固定为 `zenith-owned-face-material-v1`，且需显式 `enabled: true`；
`sources` 分别钉住同一套 `mesh`、`bone`、`anim` 的 SHA-256，另外需要 `descriptor_sha256`、
`expression_sha256`、独立剪辑清单里相符的 `action`、`topology_uv_sha256`、权利人确认的
`region: [u0, v0, u1, v1]`。拓扑摘要输入是按顺序拼接的 Float32 小端 UV 与 Uint32 小端索引。
配置只在本机读取。此实现不推断原版角色是否有适配 UV，也不代替游戏渲染。

「有样式高清快照」用相同的定格姿势与绘制程序生成 1920×1080 PNG，可保留薄透镜景深、Oklab 染色、
摄影灯和获准脸部材质的角度。在编码时移动滑杆不会改变已冻结的帧。旧 8K 快门仍是独立的纯几何诊断。

### 从真实旧版 KritikaModelViewer 的已选模型进入摄影棚

该入口只支持本机授权快照中的旧查看器版本。新脚本不覆盖、写入或重新扫描原工具，
也不索引它的商业原包。将已获准的松散网格位于独立本机工作区的 `Resource/` 下，
准备同一网格/骨骼/动画 ZIP、动作表、绑定及脸部许可，然后显式运行：

```text
python -B model_viewer_upgrade/zenith_legacy_start.py --viewer-dir <本机旧工具目录> --resource-workspace <工作区> --approved-mesh Resource/<网格.mesh> --motion <已许可动作.zip> --expressions <动作表.xml> --bindings <剪辑绑定.json> --face-material <脸部许可.json>
```

可重复指定 `--view-mesh Resource/<其它网格.mesh>`，让旧查看器展示这些松散网格，
但不把其送入摄影棚。打开终端给出的本机地址；在原模型列表选中获准模型后点
「Offline studio: selected owned model」。程序同时对照实际解析网格、连续顶点/索引
拓扑和机主许可，然后送入同源已校验动作路径。原查看器的普通模型不会被改成获准对象。

### 本机双侧切割（Linux，默认关闭）

这不是旧的碎裂记录播放器，也不是原版游戏动作。只处理你明确拥有、预先
批准 SHA‑256 的静态闭合 FE126 `.Mesh`。保留原索引，不修洞、不变更源
文件；成功才显示两个独立的半体和橙色封盖。当前限 512 KiB、512 顶点、
1,024 三角面；不支持蒙皮、原档案或商业素材。

在受控 Linux 构建目录执行：

```sh
OUT="$(realpath -- "$HOME/zenith-native")"
make -C engine_physics_next "OUT=$OUT" "$OUT/libkritika_physics_next.so"
sha256sum "$OUT/libkritika_physics_next.so" /path/to/your-authored.Mesh
python3 -B model_viewer_upgrade/p9_workshop.py \
  --cut-library "$OUT/libkritika_physics_next.so" \
  --cut-library-sha256 "$CUT_LIBRARY_SHA256" \
  --cut-mesh-sha256 "$MESH_SHA256"
```

用输出的本机端口打开 `/zenith`，点击 **Local FE126 sealed mesh cut**，
选取同一份网格并输入平面法向和距原点的平面常数。有两件以上自有素材时
可重复提供 `--cut-mesh-sha256`。不提供这些参数时不加载库、不公开入口。
只在工坊同源解析选定字节，不接受 HTTP 文件路径，不对外监听。响应的
摘要用于确认收到的内容未变，不是对服务器身份的证明。界面实测单次耗时
不是 500 次性能验收，也不代表原版客户端、Windows 或实服已通过。

本仓持久回归：

```sh
python3 -B model_viewer_upgrade/test_zenith_cut.py
python3 -B model_viewer_upgrade/test_zenith_cut_browser.py \
  --chromium /path/to/verified/chromium --library "$OUT/libkritika_physics_next.so" \
  --library-sha256 "$CUT_LIBRARY_SHA256" --output /path/to/new-isolated-directory
```

浏览器测试只为第一方程序生成带孔网格，不需任何以前的证据、截图或商业
素材。它会分别检查默认/开启、两个 WebGL 半体、原生封盖孔洞、合法未击中、
开口及未授权输入、原查看器与旧碎裂路径。

### 有约束的刚体横移时序重建

已导入、身份摘要已核且无蒙皮的首方网格，可另勾选「本机作者刚体平移重投影」，
再配合空间重建、时序历史和横移滑杆。用当前与前一帧**实际渲染**的平移统一重投影，
仍逐像素核对旧深度。大幅跳转重新取首帧，不把旧画面带入新位置。
旧模式不加纹理，光学预算不变；蒙皮、未知动作和构图组合不从此开关得到历史。
Chrome 159 软件 WebGL 首方片段横移 0→0.06 时，50,388 像素获得历史权重，
408 个可见像素、109,204 个背景像素拒绝；0.06→0.28 跳转不再重用旧历史。
尚不能将可见拒绝里真正的遮挡揭露与边缘过滤分开统计；这不是原版或 Win11 的验收。

### 作者预览的自适应缩放与刚体历史并用

打开「本机帧预算预览」、时序历史和新并用开关时，自动暂停作者火点层，
让缩放器使用实际为零的近远火点数量；其他配置仍走原路径。附件预算不足
时先停用历史，保持外层画布和 UI 大小不变；预算恢复后用当前帧重新起始，
不直接混入低预算前旧画面。没有硬件查询样本时只报告 CPU 提交耗时。

真实 Chrome 159 软件 WebGL：48 MiB 上限时首方 RGBA32F 附件名义占用
46,080,000 B；切到 12 MiB 时变为 12,557,088 B，内部画面 739 × 472，
外层仍 1000 × 640，回到 48 MiB 后重新起始且下一帧使用静态深度检查。
这些是显式切换预览设置后的实测，不是驱动显存、真机温度或 Win11 帧时认证。

### 首方 streamed-map 地形预警环

打开有明确 SHA 绑定且包含作者几何的槽位，选中一个摆件，再打开 SDF 环。
距离在实际 WebGL 片段着色器中按三维斜面三角形上的插值 XZ 计算；
不向竖直面或地图上其它摆件投射，切到无摆件槽位自动清空。关闭后恢复原像素。

Chrome 159 软件渲染首方斜面获得 25 个饱和红色环像素，竖直面逐字节不变，
关闭逐字节复原，切空场关停，未发外网请求。它是作者预演，不读取未来输入，
不能表示来自原版招式的预警、伤害、雪泥形变或 Win11 实机。

### 作者自动气候与可移交外观预设

HDR 独立街景的自动气候是显式开关，按同一作者日夜时钟推进。
雨粒、墙雾、积湿分开变动，关掉后找回手工选择而不是用当前自动值覆盖。
首方页面在 Chrome 159 软件 WebGL 中自然经历晴、雨、停雨仍湿、复干；
四帧实际像素与照度不同，停雨样本仍有 91% 路面湿度，关闭恢复 32% 手工值。
此次 headless 看不到真正的 document.freeze，不能据此认证后台冻结。

Workshop 本地作者染色现在支持把两个原位材质槽的精确颜色下载成 JSON，
重置后用文件选择导回，只有网格和槽定义两份 SHA 匹配才整组应用。
Chrome 实测两色保存、重新导入画布逐字节相同；错网格摘要不动当前画布，
关闭之后恢复原图。没有连接角色库、原版页面、实体显卡或 Win11 原生主城。

### 首方步行布局页

工坊默认不开步行页。操作者要选择与生产 CLI 同样的已知 TSV、摘要、场景、扇区
及起点，不把这张作者图命名成零售地图，也不允许页面上传图或改变授权：

```sh
python3 -B model_viewer_upgrade/p9_workshop.py --port 0 \
  --author-walk-layout "$LAYOUT" "$SHA256" "$STAGE" "$SECTOR" "$CELL"
```

已有可删墙记录的布局另需要在进程启动时显式使用
`--enable-author-walk-openings`；选中的布局仍会走同样的门锁和边界检查。
页面只在本机显示步进，固定图的权威步进由 `verified_graph` 与 `stride` 决定，
不是网页自行批准。Chrome 软件运行中真按钮操作使 80→81→80 往返，
真实门向东被留在 86，所有三步与 CLI 结果相同，关闭后清空画布。
仅适用于准确绑定的首方布局，未运行原版图、商业素材或 Win11。

### 固定镜位下，作者外观和时序可以合用

同一首方、无蒙皮网格绑定准确的槽定义时，可以在固定镜位并用染色、
自适应预览和时序；网格、槽定义摘要、是否启用与整组颜色纳入同一历史标记。
导入、改变或关闭时先归零历史，不留下上一颜色。染色绑定时，仍不给旋转
或平移重投影授权，仍沿用现有名义附件上限。

Chrome 159 实际工作台中 30/30 提交样本，自适应内画面 600 × 384，
外框 1000 × 640。导入两种新颜色后第一帧明确重置，之后稳定帧恢复深度历史；
颜色控件与画面均变，48 MiB 上限内名义附件 16,588,800 B，未发外网请求。
这不是物理 GPU、原版客户端或 Windows 性能认证。

### 同源缓存的作者贴图

流式地图摆件可显式绑定同一 CHD 缓存内的作者 RGBA 小贴图（最大 64 × 64），
同一绑定固定贴图 SHA、网格正确顶点数与 UV。缓存命中并经大小、摘要和像素格式确认，
实际 WebGL 片段着色器才进行取样。无此绑定位仍显示原色，不回源找同名裸图。
首方 Chrome 冷载 A→B→A 取样为 [618,0,206]→[0,670,223]→[618,0,206]
个指定着色像素；错贴图摘要拒绝并清除旧图，0 JS 页面错误。
这是作者颜色图，并非原版 DDS/GLB 法线、Windows 或缓存时延验收。

当前已核布局拥有贴图对象，只有换布局、关闭网格或加载拒绝才释放它们；
同一布局变换相机或绘制摆件不重复上传。这不跨地图保留贴图，也不会让旧地址
落到新布局。真实 Chrome 软件 WebGL：冷载 A 上传 1 次，随后两次镜位切换仍为
1 次；切到 B，累计上传 2／释放 1。回到 A 后关闭网格为累计上传 3／释放 3，
存活数 0。另从 A 切到摘要不符的 B，旧图释放且画布隐藏，存活也是 0。
A、B、A 的实际颜色取样仍与本轮前一致；未测耗时或物理 GPU 占用。

### 近远两级 PCSS 在同一接收面合成

观察室仍默认左右展示近、远级。显式切到连续合成时，当前接收点根据光空间位置
在近级覆盖内采近图、过渡区用平滑权重合成两级同一 PCSS 结果，超近图用远图；
落在两级外保持明亮，不夹住边缘深度制造假阴影。两张深度图仍由当前真实作者网格绘制。

实际 Chrome 159 软件 WebGL 首方场景：分别观察到 784 个近级、5,184 个远级、
816 个混合像素，横移后为 784／5,288／776；调整光斜率真阴影变化。
切回同一镜位及光斜率的旧双图逐字节一致，无外网。仅本机观察室，
不是原版 CSM、GTAO、实体 GPU、帧时或 Win11 的验证。

### 作者正交网格的可选近似地平线遮蔽

工坊主画面可另开八方向近似 AO，从本帧 D24 深度和现有正交投影重建近似位置，
用局部相邻点估计法线并拒绝背景、深度突变或越界。从真实深度得遮蔽后合入同一画面，
不加额外纹理或附件。遇到未支持的动态对象、透视或渲染模式，回到旧画面而不沿用旧 AO。

Chrome 159 软件渲染的自制平面与抬高挡片产生 5,664 个改变的像素，
平面远处和背景检查点不变；禁用后逐字节恢复原画，无外网。
只支持这一作者正交预览；不代表多次反弹、彩色 GTAO、原版或 Win11，
也没有将软件渲染耗时当成 GPU 性能。

### 流式地图复用作者气候时钟

已经验证贴图 SHA 的首方缓存摆件可显式开启作者气候着色。日夜与雨、墙雾、湿润
沿用既有作者街景时间线，作用在同一真实 WebGL 贴图画面，未添加原版材质或读取
同名裸图。同一布局控制光度、雾色和表面高光；切图、加载拒绝、停用时清除本布局
的计时及选择，不复用旧气候或贴图。

Chrome 软件 WebGL 实测真实作者地图：原画、作者干态、雨后湿态三帧各不相同；
初始降雨、雾、湿润均为 0，模型照度 0 lx；雨停时仍有 63% 雾、
92% 湿润与 21,475 lx 模型照度。关闭作者气候恢复默认画布逐字节，换图/错摘要
清除画布及控件，0 页面错误。不是原版主城、真实镜面反射、体积雾或 Windows 验收。

### 作者步行：显示下降支路

开启同源作者步行后，可以另外选择显示两条离散下降支路。只采用已核验
图的临界边，从两个端点沿同一低星梯度走到不同的临界根。金线是临界边，
两色线是各自的下降支路。等高场只有格序变化，不表示真实坡度；未解算
上升支路，不是完整 Morse–Smale，也没有让显示层开放门、传送或无地面边。

真实 Chromium 159 作者 U 形通道：关闭隔断无临界边；显式应用已有
内部开放之后现一条临界边 `167–168`，两支分别抵达 `104` 和 `108`。
浏览器真实绘出三种标记色，关闭显示原画恢复；门、传送边和虚空仍关闭。

### 同一缓存视图流式取图

每次地图预览只打开一份只读 CHD/LZ4 缓存视图。同一视图校验地图、摆件、
所绑贴图和作者缺失特效的存在性，随后关闭两个映射；仍逐件核对原 SHA
和资源范围，不跨请求留下旧布局。相机的本地网格提取也共享一份视图。
一次真实浏览器切图确认两份作者地图各用 1 个视图读 3 件所需资源，
分别实际画 439 个红与绿像素；同名作者效果只检查存在，不执行或读其字节。
这不是实体 GPU、原版地图或加载耗时门禁。

### 作者地图在传送边前可选预读

配置两张固定地图、同源步行数据后，可另外传
`--stream-map-warp-warm CELL TARGET_KEY TARGET_SHA256`。服务器只
绑定步行图中唯一、仍关闭的作者传送边的相邻格，另一个槽位与摘要
必须已明确授权。没有该绑定不出现开关；开关默认关闭。只有
正常走进该格，才用现有上限 4 MiB／10 秒预读另一张布局；本次
步行至多一次，不自动显示、更换地图或开放传送。实际手动选图
才会消耗该次缓存。退出或重开步行、关掉选项或改图，会清理相关
自动缓存；手工预读按原来规则继续。

真实 Chromium 159 作者地图：默认到 85 格不预读，开启本身、闭门
尝试和绕到别处均不预读。86→85 的合法步进才请求另一图一次，
眼前画面不换，之后手选直接用缓存；返回再选才重新发请求。
原有门和传送边仍拒绝跨越。未验证原版传送或加载时长。

### 道场：查看原生实际测试过的回溯区间

已有本机已接受动作 JSON 可以用
`tools/zenith_dojo_view.py --strike-recording RECORD --recording-sha256 SHA --library LIB --library-sha256 SHA --output JSON`
复演并在已有道场页文件入口查看。仅接受原生逐帧摘要完全一致的首方本机记录。
网格中的线段以原生当时的施法者位置锚定，文本显示逐个回溯样本、竖直区间、
水平几何区间及原生确认的命中或防护。水平区间只供说明，不重新裁决战斗。
不是用最终位置重建判定、原版技能盒或胶囊。旧 DLR1 查看方式不变。

同本机 60 Hz 原生逐步复演中，第 5 帧受保护、第 18 帧命中、第 60 帧
超距挥空；60 帧摘要一致。Chromium 159 逐次实际绘出历史段，错帧清空、
旧 DLR1 仍可打开，没有外网请求。不是原版、真实网战或 Windows 验收。

### 作者地图支持明确的竖轴刚体摆放

传入作者网格 sidecar v2（`zenith-author-map-mesh-v2`）时，可为每个绑定摆件
给整数 `yawQuarterTurns`（0–3）。只接受原始作者地图同一摆件的四种精确竖轴
右手刚体矩阵；不改原地图，不读取 .modelinfo，不推测原版矩阵约定，不做缩放。
同一网格按原始枢轴和已验证矩阵绘制，遗漏方向按旧平移合同，错方向／镜像请求
拒绝并清除已有画布，不能降级到错误姿势。原 v1 平移合同保留。

真实 Chromium 159 先从同一份作者 CHD 包画出同网格平移与 90° 两个实例，
然后拒绝了另一个摘要正确但包含镜像的布局。两个原实例分别出现 142 和 458
个相应色像素；拒绝后画布无残留，未联网。不是原版、实体 GPU 或性能门禁验收。

### 作者动画挂点的 240 Hz 雪面刻痕

用现有 Blender `bone-ribbon` 入口选已固定摘要的本机动画、真实非根骨和挂点偏移，
额外传 `--groove-plane X Y Z RADIUS --groove-output FILE.json`。平面与挂点
在同一作者世界坐标；不猜原版武器和地形。将 JSON 交给本机 `/zenith/life-replay`
并打开压痕显示，用滑块查看。只在真实 240 Hz 样本从上向下穿过有限作者平面时，
沿穿越方向写入既有 R16F 高度图。默认不刻痕，回退过穿越点或关闭恢复。

实际 Blender 4.3.2 从 5 个作者动画帧得到 17 个原生样本，穿越发生在 6→7。
Chrome 159 读取后 268 个高度格改变，停用或回退画布逐字节恢复。只验证
作者平地与真实客户端渲染组件，浏览器只核对文件结构而不替来源背书。

### 单独作者步行画面显示同一低星匹配的对偶上升

二维方格拓扑原来的下降显示不改，另可选择对偶上升，从有相邻面的临界边
进入真实方格，再通过该方格的匹配边到同一复形中的另一面。青线连实际
方格与边中心，浅灰是边界，粉色是临界面终点。显示不增加坡度、开门或传送；
“上升”是对偶梯度方向，不是垂直高度或三维原版地形。

Chrome 159 在真实作者带洞平地看到支路通过两个相邻方格后到达边界，
关闭恢复，门、传送和虚空均保持关闭。另在只读 5×5 作者高程中实算到
一个临界面及一个边界，没有在步行画面验证该高程临界面的像素。

### 主流式地图也显示已绑定作者方格的对偶路径

进入有同源步行绑定的主地图后可单独开启对偶上升显示；只有实际步行布局
与来源摘要相符才启用。复用同一匹配和作者地图中每一格固定的世界格心，
计算方格／边的重心，再投到当前透视或平面视图。关闭、切图和改变步行模式
清除该层，不改门、传送或虚空。只是同一二维复形在不同相机下的观察，不是
原版可通行性或三维 Morse–Smale 系统。

Chromium 159 主图实测：真边界支路在透视和俯视均能绘制，切到未绑定图和
切回都不留叠加，门、传送和虚空依旧关闭。没有对外请求。

### 用现有回放对照页查看真实同窗分支

`python tools/zenith_live_branch_view.py --receipt FILE --receipt-sha256 SHA --library SO --library-sha256 SHA --output NEW.json`
先用固定摘要的原生库核对完整原局、共同前缀和分支，随后可在
`/zenith/life-replay` 选导出的 JSON。只显示同一时间刻度的共同区间，
不导出控制字或席位 ID，不写原回执。长记录仍核对整段，只在输出需要时
截短可见区间，以符合现有浏览器文件上限。

实际两手柄同窗回执全量重演：原 11 帧、分支 7 个新帧均一致，
网页只显示第 1–8 帧；第 1 帧相同，第 2 帧位置和画面不同。
即使改动显示区之外的原局第 11 帧也拒绝导出。
这是本机非排位回放，未验证原版、网战或 Windows。

### 原作者已授权步道的双面坡道

本机工坊启用 `--stream-map-surface-step START END OBJECT FACE_A FACE_B` 时，
地图、绑定的作者地板、摆件位置和网格都沿原 CHD 摘要来取。两面须共用一条
索引边且朝上、坡度不超 1:2；起终点严格位于各自面，交点必须是经验证的缝边
中点。只接受闭合图已有的双向步道，不开原受保护的门、传送边或虚空。
需要同时显示这张图的已证网格，并显式勾选双面步道。其他未绑定的移动在这个
模式不提交；关闭模式恢复普通地板视图。

真实 Chromium 实测缓存图上 57→58 的同层端点都为 100 毫米，
经共享边 225 毫米折面，22 次实际角色绘制均移动，峰值比屏幕直线高约
1.48 像素。三条保护边仍闭合，反面绑定被拒，换图清除状态；零外网请求。
这是指定作者可见步道，不是通用 3D 碰撞、原版行走或 Windows 验收。
