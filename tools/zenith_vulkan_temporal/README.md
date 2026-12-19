# KTSSR 软件 Vulkan 真片元回归

在 Linux 上用真实 `TemporalMain` 片元、五张 RGBA32F 纹理和 UBO 渲染全屏图。和同一冻树里的 GLES 及独立 CPU 参考比较；旧的未中心化方差是反例。三次独立进程的输入与读回字节须完全一致。

依赖本机 GCC/C++17、Python/NumPy、EGL/GLES、Vulkan loader；SDK 头文件及 CPU 软件 ICD 须来自事先验证的官方来源。使用可信的本地 DXC；工具不下载或安装软件。例如：

```bash
python -B tools/zenith_vulkan_temporal/check.py \
  --source . --sdk /path/to/vulkan-sdk/include \
  --dxc /path/to/dxc --icd /path/to/cpu-icd.json \
  --output "$WORK/ktssr-new-run"
```

将 WORK 与 TMPDIR 设置到有足够空间的已批准磁盘，避免内存盘。用不存在的输出目录，不要指向冻源码。Linux 结果在 `summary.json` 和各轮 `report.json`；图像、原始输入和中间编译产物不入版本库。阈值：跨后端每通道绝对差小于 3e−6；Co/Cg 双精度角差小于 0.05°，任一色度向量范数小于 1e−4 的像素另计，仍参加绝对差检查。三个场景覆盖近灰、高饱和、静态与 1/8 像素运动；没有读取游戏资产。本工具不运行原生 Metal 或 DirectX，不能单独证明 EO‑08。
