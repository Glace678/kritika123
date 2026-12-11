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

将同目录的 kritika_skin_addon.py 放入现有查看器插件目录，先在副本上显式启用，不覆盖原解析器。使用：

    import kritika_parser
    from kritika_skin_addon import install
    install(kritika_parser)
    mesh = kritika_parser.parse_mesh_bytes(data)
    glb = kritika_parser.export_glb(mesh, png_bytes)

只接管已声明的 FE126 动态布局；原实现继续处理 FE125 等。原生是 LE，索引按分隔符验证 16/32 位，权重绝对字节偏移可从 API 读取。用 --vertex-spans 获取全表偏移。每条记录只接受给定 type/version/reserved 与1–4权重；无非负有限的可靠权重或无法推得法线时不猜。有合法相邻三角形时，用其几何修复退化法线。

骨骼可读取已知 name/parent/matrix，未知尾不解释。若提供 .bone，可以把已知名称和父子关系挂入 GLB；原始矩阵坐标顺序与骨骼绑定块涵义仍未完全认证，默认文件明确标注为 identity bind 预览。仅当调用者能提供独立认证的两组列主序矩阵才写入实绑定，插件不伪造真实动画轨迹。每个图元分批不超70关节，保留 glTF 的全skin索引；可选嵌入 PNG 和原 UV1。README 原有中间表示动画工具继续工作。

在独立插件目录运行 python test_kritika_skin_addon.py；在完整仓库运行 python tools/test_p6_native_mesh.py。后者含381顶点布局精确夹具、全偏移、非法输入、复验字节、两次修复和真实 PNG GLB 内容。复审仍需用用户本地松散样本与现有查看器界面验证。
