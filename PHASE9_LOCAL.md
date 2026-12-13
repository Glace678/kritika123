# Kritika P9 · 离线增量工具

**用途**：将本人持有的脚本、动作表、模型及特效在本地做可撤销的实验。不要复制历史登录配置；安装器只采用去凭据模板。使用原游戏及存档的独立测试副本。关闭客户端再安装。没有任何补丁要写入被保护的 EXE、DLL 或账户数据。

## 1. 常规覆层及启动器

在完整客户端仓库中操作，PowerShell 5.1/7：

    .\tools\p9_windows_verify.ps1 -Action Test
    .\tools\p9_windows_verify.ps1 -Action Install -GameRoot 'D:\GameCopy'
    .\tools\p9_windows_verify.ps1 -Action CSC -GameRoot 'D:\GameCopy'
    .\tools\p9_windows_verify.ps1 -Action Rollback -GameRoot 'D:\GameCopy' -BackupDir 'D:\GameCopy\overlay-backups\<本次日志目录>'

安装与回滚按字节校验；检测到本地编辑会拒绝覆盖。CSC 是另一个明确的本地编译步骤，安装日志不覆盖手动构建产物，请另留旧启动器。四档包含核显节流、核显插电和两种 144 Hz 目标。程序按电源和枚举显示适配器选择配置，托盘设置下次启动生效。档位是目标而非实测帧率。

## 2. 仅对拥有原始数据且哈希匹配的测试树使用

    python tools/p9_test_v4.py 03_starter_kit fresh-report.json
    python tools/p9_turbo_v4_compiler.py build 03_starter_kit build-eco --tier intel-eco --weather rainstorm-wet
    python tools/p9_layers.py apply build-eco rollback-point Resource MapRoot ShaderRoot
    python tools/p9_layers.py rollback build-eco rollback-point Resource MapRoot ShaderRoot

Resource 下需有 Common/Database/Action/Player 和 AppleMain 等真实目标子树。MapRoot、ShaderRoot 要匹配输入目录层级。先只对资料副本执行；输出、备份、数据树必须分离，不能从未知商业封包推测磁盘映射。个别文件在源树不存在、已由其他 Mod 改动或打包前后路径不一致时保护性停止，不能删掉校验强行使用。整合器消费 v3 注释和空白压缩，先以动作表为基线生成展示层，再压缩白名单浮点；地图在有证据时先编译导航，最后写天气。音频与脚步绑定侧表需要引擎宿主消费，不能当作原生运行确认。

    python tools/p9_turbo_v4_compiler.py xml Common/Database
    python tools/p9_turbo_v4_compiler.py font FontConfig_zh-Hans.txt Resource 03_starter_kit
    python tools/p9_shader_packager.py ShaderRoot staged --tier gpu-max
    .\tools\p9_windows_verify.ps1 -Action FXC -ShaderRoot 'D:\Shaders' -Output 'D:\NewFXC'

xml --out 为单独可撤销覆层，内存需容纳变更前后字节。不要再覆盖已经重写的同一动作表。font 默认删除 0 项。只在无未知编码并具备匹配本代文件哈希、引用树哈希、人工核证过动态引用及具体许可删除键时才接受 --proof。当地未提供完整 Include 树时不能据此推断 FXC 或旧驱动兼容性。仅明文且校验通过的 Shaders 对允许同长替换；不解密、不重新解释不明索引。

## 3. 预览、动画和物理

    python tools/p9_skeleton_anim_studio.py example.glb --test
    python model_viewer_upgrade/p9_test_native.py another.glb
    python model_viewer_upgrade/p9_test_workshop.py
    python model_viewer_upgrade/p9_workshop.py
    make -C engine_physics_next
    ./engine_physics_next/check

3D 工坊只监听本机，使用 Python、NumPy、现代浏览器；自动化前端逻辑测试另需 Node。打开输出的本机地址，选择 JSON 或查看原创示例，拖动时间轴。标准 glTF 播放使用线性蒙皮；DQS 是离线参照，不强行改用非标准 glTF。真实数据需要明确矩阵约定和与源字节匹配的动画布局；例见 p9_test_native.py。若只有未知 .anim 文件，不猜位移、帧率或字段意义。

## 4. Windows 验收

    .\tools\p9_bench_thermal_ab.ps1 -GameRoot 'D:\GameCopy' -Destination 'D:\FreshAB' -Pairs 3 -Profile ultrabook-intel-cool-45fps

可传 -PresentMonExe 指向本地工具。所有测量均保持原基线检查。缺失温度/帧时间传感器时不能推算功耗、发热或帧率。不同配置测试需重复同一场景并保留原始日志。
