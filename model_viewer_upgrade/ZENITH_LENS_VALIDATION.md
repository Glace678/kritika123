# 工坊镜头与快门：可独立复跑的 Linux 范围

- 工坊原预览的 ThinLens 先按 D24 纹素分辨前景，再平均颜色，不让普通双线性筛选先混入远景。两侧局部深度斜率方向矛盾时不外推；相同平面上保留原离焦滤波。
- `tools/zenith_lens_webgl_capture.py` 可用现有受信任 Chromium 和旧版文件复跑。先用 `git show 02939eaac7dddb1370c8f0de89c31e6785ec64f1:model_viewer_upgrade/zenith_optics.js` 写出该只读对照，再传入 `--before`。不下载浏览器；网页仅发本机回环请求。
- `tools/test_zenith_workshop_roll.py --chromium <已验证浏览器>` 用实际工坊页面、原创双骨骼夹具检查旧预览与光照预览的滚转、归零和动作冻结。
- `tools/test_zenith_tiled_photo.py` 的离屏快门仍是诊断色，和本页的预览滚转、游戏材质及景深无关。独立冷验读取 3 种分块布局的 8K 全像素 PNG，再核对所有接缝。
- 这里不等同游戏内自由摄影。尚未核实全场景冻结/6-DoF、D3D9、HDR 圆光斑或 Windows 真机。
