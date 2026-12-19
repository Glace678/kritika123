# 连续刀光历史测量

这是 GV‑40 的首方 Linux 软件候选，不是完整门禁签字。场景使用真实原生
kpu_ribbon_keys 的三维 Bishop 标架，CPU 对实际三角形进行屏幕仿射插值、
深度测试和遮挡。它并非原版游戏材质、GPU 前端几何管线或 Windows 实机。
同一输入随后由 SwiftShader Vulkan 运行新编 TemporalMain，并由 GLES 对照。

依赖 Python 3.11 和 NumPy、C++17/20 编译器、Vulkan SDK 头文件、
Vulkan Loader 与 SwiftShader、EGL 和 GLES3 软件驱动，以及 DXC。
spirv-val 可选。不下载任何工具、商业资产，也不读取玩家目录。

从客户端仓库执行：

    python3 -B tools/zenith_vulkan_temporal/run_ribbon_history.py \
      --source "$CLIENT_ROOT" --output "$EMPTY_PARENT/new-ribbon-proof" \
      --cxx "$CXX" --dxc "$DXC" --sdk "$VULKAN_SDK/include" --icd "$SWIFTSHADER_JSON"

若驱动依赖不在默认位置，加 --driver-library-dir。三个独立进程各跑 7 帧并
把真实输出递归用作历史。首帧运动严格为零，后续至少达到 8 px。保存所有
曾被刀光覆盖区域的无损值和全帧摘要，独立复算刚腾空和曾覆盖区域，残影
分母是同像素曾见刀光和背景的最大线性色差。关闭深度、同时关闭深度和射线
是应失效反例；单独关闭射线不强制失败。没有验证原版运行、DirectX 或 MSL。

此前独立候选的最坏局部残影 0.007238%，后端像素最大绝对差 9.54×10⁻⁷，
关闭深度后最坏 70.86%；仅关闭射线仍通过。此处新增目录化入口不是那次
运行的回执。提交只含源码和说明，原始证物与工具链不进入 Git。
