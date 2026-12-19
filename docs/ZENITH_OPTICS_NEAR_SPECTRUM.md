# Zenith：原生结构张量近平谱方向回归

两项现象必须分别验证：YCoCg 颜色从盒中心发射同一条线裁剪；结构张量从特征方向决定各向异性采样。两者共享同一光学算术源，后一项此前在两个特征值接近时把量级较大的最大特征值与对角元素相减，导致像素方向不稳定。

修复直接取 \(d = J_{xx}-J_{yy}\) 和谱隙 \(g=\sqrt{d^2+4J_{xy}^2}\)。选择主分量，法向为 \((g+d,2J_{xy})\) 或 \((2J_{xy},g-d)\)。两种写法与原特征向量同方向，但避免先求迹、再把迹减回。保留既有各向同性回退、YCoCg 射线和时域遮挡公式。

在 Linux 的真 GLES 3.0（llvmpipe）和 HLSL 编译出的 SPIR-V 1.0（SwiftShader）上，三个独立进程分别读取 4,096 个近平谱像素。旧版每个后端有 7,847/12,288 个超出 0.05°，最大 19.43294°；修复后有 0 个，最大 0.000004334°。第四组严格负控使旧产物正常退出 1，修复后退出 0。所有比较使用独立 float64 对称矩阵特征分解；原始坐标、输出及每组产物摘要可在隔离目录复验，不读取游戏图像。

为确认真实空间着色入口，另跑三对冷进程，走实际两次 GLES 绘制，分别从 720p / 1080p 扩到 3840×2160，比较逐像素 Keys 双三次与解析图。两种分辨率峰值越界均为 0，维持此前的 PSNR 与 SSIM 优势。没有将可移植数值或软件设备时间写成显卡性能、Metal 输出、D3D9 兼容或原版游戏画质。

本仓工具需要 glslangValidator、spirv-val、spirv-cross、Linux 软件 GLES 与 SwiftShader ICD，另需已安装的 NumPy。显式传入此机可信的只读工具与驱动路径，输出须为新目录：

    python3 -B tools/zenith_optics_near_spectrum.py --source . \
      --tools /path/to/verified/compiler/bin --icd /path/to/verified/vk_swiftshader_icd.json \
      --seed 71003 --output /path/to/empty-proof-dir

MSL 已转译，未在 Metal 上运行；不签收完整 EO-08。D3D9/FXC 和原版游戏接线仍待确认。
