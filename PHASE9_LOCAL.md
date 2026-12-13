# Kritika P9 · 离线增量工具

**用途**：将本人持有的脚本、动作表、模型及特效在本地做可撤销的实验。不要复制历史登录配置；安装器只采用去凭据模板。使用原游戏及存档的独立测试副本。关闭客户端再安装。没有任何补丁要写入被保护的 EXE、DLL 或账户数据。

## 1. 常规覆层及启动器

在完整客户端仓库中操作，PowerShell 5.1/7：

    .\tools\p9_windows_verify.ps1 -Action Test
    .\tools\p9_windows_verify.ps1 -Action Install -GameRoot 'D:\GameCopy'
    .\tools\p9_windows_verify.ps1 -Action CSC -GameRoot 'D:\GameCopy'
    .\tools\p9_windows_verify.ps1 -Action Rollback -GameRoot 'D:\GameCopy' -BackupDir 'D:\GameCopy\overlay-backups\<本次日志目录>'

安装与回滚按字节校验；检测到本地编辑会拒绝覆盖。CSC 是另一个明确的本地编译步骤，安装日志不覆盖手动构建产物，请另留旧启动器。二轮新增老卡、轻薄本和高端配置，八档分组通过硬件矩阵选取。程序按电源和枚举显示适配器选择配置，托盘设置下次启动生效。档位是目标而非实测帧率。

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

## 5. R2 的输入与验收边界

1. [GM 观察台](gm_app/README.md) 使用本地服务端内置的控制面，默认关闭。仓库不携带测试数据库或口令。
2. 组合旧资料包与新资料包时，请在新目录复制 database_all_32_classes、fx_samples、database_villages；
   以真实的 Shaders 源码树作为 shaders_extracted，保留 Include、Mesh/Code 等完整相对路径。
   将新增的三张地图连同水图索引保存在 maps/sample_water_maps。旧示例目录只有部分着色器，不能混用。
3. 先验证两档，再对副本做正式分层。以下所有输出都应指向不存在的新路径。

       python tools/p9_client_checks.py CombinedKit review
       python tools/p9_test_v4.py CombinedKit layers.json
       python tools/p9_map_water_unlocker.py CombinedKit/maps/sample_water_maps nav-output
       python tools/p9_hardware_matrix_sim.py --output estimates.json
       python tools/p9_texture_budget_auditor.py test

4. 水深候选不等于可拆碰撞墙。缺完整外包框、保护区或深度证明时，正确结果是保留碰撞。
   未实编的 HLSL 不作为 FXC 通过；对本地源码副本调用第 2 节 FXC 命令，并在 Windows 检查生成的
   .asm、着色器目标、算术指令、材质绑定和旧驱动行为。不要把生成的代码强行塞进未知索引或直接覆盖原资源。
5. 模拟器使用的 60 档样本不会给出真实设备市占率、低帧或功耗。合成 DDS 压力样本也不能代表整个游戏包。
   大小审计、实际带宽采样和用户端跑图耗时应独立记录。
6. 新的骨骼导出器使用两套已有输入的原生结构。DQS 是离线对照；SDF 示例以程序化头部为输入，
   不是角色原画。engine_physics_next 和 vfx_engine_next 中的计算及演示是独立测试，未修改游戏二进制。

### 回读导出的 GLB，而不是只检查源模型

同一目录应包含两个角色子目录、各自的标准文件名以及 LOD0 至 LOD3 副本。安装 Python 3 与 NumPy 后运行：

    python tools/p9_verify_lod_export.py MyRigOutput

校验器不导入导出器或资源原件。它按小端读取二进制块，重建关节树、TRS 及逆绑定矩阵，在每个实际关键帧
对四档网格蒙皮，检查权重、三角形、边、相同位置且同一权重的描边断缝。服装开口保留边界；
同一位置不同骨权重另计，不据此推断整个人体、所有换装或游戏中所有视角绝无裂缝。
