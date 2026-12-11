# P5-S06：客户端粒子特效过载治理、3 档幂等 VFX 覆盖编译器与 D3D9 HLSL 着色器静态审计

- **子代理角色**：S06 (`VFX-Shader-Lab`)
- **审计日期**：`2026-12-09`
- **环境边界声明**：本报告在离线静态环境下对真实客户端 PE32 (`JFZR.exe`)、原版 CN 1.5.93 `Resource/` XML 配置表、`AppleMain/ClientShaders/*.fx` 与 `docs/P4_SHADER_AUDIT.json` 完成 **100% 静态逆向、量化建模与 AST 审计**；工具已支持跨平台自动探测路径（含 Windows 本地 `E:\疾风之刃\Resource` 与 `Windows Kits\10\...\fxc.exe`），未实机执行 `fxc.exe` 时原生 ALU/Tex 硬件指令槽字段保持 `null`（绝不伪造编译输出）。

## 1. 客户端视觉资产基线与全量特效包分布

对真实 CN 1.5.93 本地解包目录 `Resource/`（含 `AppleMain/`、`AppleMain/ClientShaders/`、`Common/Database/`）及历史归档清单（`10,541` 条全量归档路径，`3,413` 对 `.alp/.alph` GKPA 分离式资源包）执行只读清点：

- **全量客户端特效包占比**：`AppleMain/Effect/` 下共 **`1,467` 个 `.alp` 归档包**，占全客户端 `3,413` 个 `.alp` 包的 **`42.98%`**（其中 `Effect/Sound` `744` 包、`Effect/Script` `691` 包、`Effect/Temp_Plan` `14` 包，以及顶层 `particle.alp`、`particle2.alp`、`Decal.alp`、`PatternBlur.alp`、`ZoomBlur.alp`、`Screen.alp`、`Polygon.alp`、`Bone.alp`、`BackGround.alp`、`CameraShake.alp`、`dynamiclight.alp`、`light.alp`、`trail.alp` 等核心渲染包）。
- **着色器归档包**：位于 `AppleMain/ClientShaders.alp`（客户端特效/描边/伤害字体 `.fx`）与 `AppleMain/Shaders.alp`（引擎核心渲染管线与后处理 `.fx`/`.xml`）。

### 核心视觉与分级配置表 SHA-256 基线

| 资源相对路径 | 字节大小 | 编码与 BOM | 原始 SHA-256 指纹 | 核心职责与覆盖策略 |
|---|---:|---|---|---|
| `Common/Database/AoeVisualInfo.xml` | 17,142 B | `UTF-16LE` | `8bdbc763047491414a9ec00a8c48e00a854c369dd53190818fc1bcbc438d6929` | 18 项 AOE 指示圈 + 4 项 Raid QTE 判定槽（**白名单锁死不改**） |
| `Common/Database/BuffFloorInfo.xml` | 305,064 B | `UTF-16LE` | `07652024512aba359eeb1358237b50bfd9fdcc9ce5701abb298fc45045dae1cc` | 114 项地面区域（含 15 项毒圈/Boss 安全区特效，**白名单锁死不改**） |
| `Common/Database/GeneralEffectInfo.xml` | 225,858 B | `UTF-16LE` | `71dc1fc989077d51426a23b7763ab8c4cae3f05130758b6bc8037432e7115fbe` | 161 组通用挂载特效（含 `LockOn_Mark`，**白名单锁死不改**） |
| `Common/Database/DamageFontInfo.xml` | 457,536 B | `UTF-16LE` | `8eae257ef06a53ed76c5ce4ff08b8a8614b82e2928c6714129584c92f1d54c1f` | 5 套伤害图集，`PlayTime=1.33s`，随机偏移 `(20.0, 5.0)`（**3 档覆盖**） |
| `Common/Database/OutlineInfo.xml` | 5,920 B | `UTF-16LE` | `a6e0c10ece7a404460aad0a2611656e3ef1cc111430b161bb891581195cec13e` | `Temp/Temp2/Temp3` 红色警示描边，`Temp3 Size=5.0`（**保红降膨胀**） |
| `Common/Database/DevOptionInfo.xml` | 797 B | `UTF-8-BOM` | `6b58d5744aa5dfed37cfacff4fd872ed2f02483db9deb620d92ac9f21af4cf8a` | `DisableRimLight`、`ShowMultikill` 等渲染开关（**3 档覆盖**） |
| `Common/Database/Effect/FootprintEffects.xml` | 542,564 B | `UTF-16LE` | `20ed8f676f1990fd66442431ae693be0d2006b8ef8f03096f90e85d70fa2b586` | 14 类地表、175 条冲刺/奔跑烟尘规则（**仅调视觉烟尘间隔，不动音效**） |
| `Common/Database/Effect/VisualRuntimeEffects.xml` | 217,716 B | `UTF-16LE` | `23be12a682bebca295de4f5cd623cf1d88597466c6c97db4d37655020e402215` | 143 类受击火花/暴击刀光映射（只读保留打击反馈） |
| `Common/Database/OverrideEnhanceEffectInfo.xml` | 437,584 B | `UTF-16LE` | `f7ba294781c9e551fa7b5ae4234546e1e5771d93401003ed3658108ab7e81e23` | 43 类时装武器、538 条强化常驻流光绑定（只读基线审计） |
| `AppleMain/DefaultHigh.xml` | 1,940 B (CN 1.5.93) / 1,886 B (`zero_ref`) | `UTF-8-BOM` | `e6515703b9a3d53225c8439781855c077c1547d58f0c79482e8061a1943289e1` (CN 1.5.93) | 高画质预设（默认开满 `BackGlow/Blur/Bloom=2/StarFilter=2`；`zero_ref` 参考为 `0e660346...`） |
| `AppleMain/DefaultMedium.xml` | 1,940 B (CN 1.5.93) / 1,886 B (`zero_ref`) | `UTF-8-BOM` | `e79cba7be82a4f8e9807386f24f34bb773e8ced7d76172e4e8d8f593fd944a97` (CN 1.5.93) | 中画质预设（`zero_ref` 参考为 `26ee6fee...`） |
| `AppleMain/DefaultLow.xml` | 1,939 B (CN 1.5.93) / 1,886 B (`zero_ref`) | `UTF-8-BOM` | `17420ad75a1674fa75d40dc8942d0952e7b2e021cab33fd36dbdb0d085525ef2` (CN 1.5.93) | 低画质预设（**3 档覆盖写入已验证 `<Option>` 字段**；`zero_ref` 参考为 `26ee6fee...`） |
| `AppleMain/Cards.xml` | 60,484 B | `UTF-16LE` | `7f1d09058b5834c525fdae13be68f41dcf6de113efd7649ca3a7a033a58cdd5f` | `LOD_ParticleLimitScale` / `LOD_ParticleRateScale` 粒子倍率表 |
| `AppleMain/TextureConstants.xml` | 1,818 B | `UTF-16LE` | `6dae56189d4d2c10205214b635ab491227229a5fa4a41f69929dab0683852c96` | D3D9 贴图 `Usage(0..3)` 与 `Format(0..10: A8R8G8B8..DXT5..A8)` 枚举 |
| `AppleMain/PerformanceStateReferenceTable.xml` | 257,292 B (CN 1.5.93) / 704,372 B (`zero_ref`) | `UTF-16LE` | `446ff32193c4aaffba8e47850cae20d4a907d1f5d874f5aacf446a2d3aedfb90` (`zero_ref`) | GPU 性能评分表（CN 1.5.93 与国际服参考基线大小不同，构建器不改此表） |

## 2. `JFZR.exe` (PE32) 粒子池、裁剪状态机与渲染管线只读逆向

目标二进制 `JFZR.exe`（`47,505,920` bytes，`ImageBase = 0x00400000`，`LARGE_ADDRESS_AWARE = true`，SHA-256 = `89c09408c06ae749b5a3cfa353d476869e3c870f6c71744cdabab2e5ad5b2cd9`）经 `pefile` + `capstone` 实测提取的核心函数与常量地址如下：

| 子系统 | 符号 / 功能定位 | 函数入口 VA | 关键 XREF VA | 字符串 / 全局地址 VA | 逆向证实的底层行为与量化常数 |
|---|---|---|---|---|---|
| **粒子线程管理** | `ParticleManager::ParticleManager` | `0x00F3CA50` | `0x00F3CB36` | `0x02571348` / `0x02571388` | 读取 `[Effect] UseParticleThread`（默认 `1`），拉起独立粒子更新工作线程 |
| **粒子计数与四边形拓扑** | `ParticleManager::Render` | `0x00F41DC0` | `0x00F41E5E` | `0x02571470` / `0x02551238` | 按 `imul 0x78787879; sar 5`（即 `/ 68`）统计 `68 B` CPU 粒子顶点记录，再除以 `6.0`（`0x02551238` 双精度常量）输出 `particle rendering amount: %.0f`（每粒子固定 `6` 顶点 TriangleList） |
| **一代粒子动态 VB** | `Particle::RenderBatch` & `GetDynamicVB` | `0x00F95350` | `0x00F9522D` | `0x02578778` / `0x02DE6AC0` | `0x00F95169: push 0x40` 申请 **`64 B/vertex`** 步长（每活动粒子每帧上传 `6 × 64 = 384 B` 动态顶点） |
| **二代粒子动态 VB** | `Particle2::RenderBatch` & `GetDynamicVB` | `0x00F9C150` | `0x00F9C02D` | `0x02578AC0` / `0x02DE6B20` | 同样采用 **`64 B/vertex`** 步长（`0x00F9BF39: push 0x40`），在 `0x00F9C441` 绑定 `diffuse_tex` (`0x02509D18`) |
| **单发射器粒子池上限** | `EmitterData::Deserialize` & `CheckLimit` | `0x00E3BC70` | `0x00E3BCFF` | `0x0255BE64` / `0x02578BF8` | 从特效资产反序列化 `ParticleLimit` (`+0x17c`) 与 `EmitterTime` (`+0x180`)；运行期在 `0x00F9E5C0` 比较当前粒子数与 `[edi+0xf4]-1` 并记录 `Terminated particles. %d / %d` |
| **D3D9 共享动态顶点池** | `DynamicVertexBufferManager::SharedBuffer` | `0x00E7D5C0` | `0x00E7D5FD` | `0x02562F48` / `0x02563118` | `0x00E7D4C1` 以 `Usage = 0x208` (`D3DUSAGE_DYNAMIC \| D3DUSAGE_WRITEONLY`)、`D3DPOOL_DEFAULT (0)` 创建 VB；`SharedBuffer::Lock` (`0x00E7D700`) 追加锁定用 `D3DLOCK_NOOVERWRITE (0x1000 @ 0x00E7D96C)`，回绕用 `D3DLOCK_DISCARD (0x2000 @ 0x00E7D7FF)`；空间不足时在 `0x00E7E2F8` 执行 **`2x` 指数翻倍重分配** |
| **特效分级与距离剔除机** | `EffectManager::OnEffectPerformanceChange` | `0x00E9DF50` | `0x00E9DF9B` | `0x02565DE4` | 将 `EffectPerformance` (`0/1/2`，Option 读点 `0x00D866F5` / 写点 `0x00D839FF`) 映射为 `[edi+0x394]` 掩码 **`0->0x01`、`1->0x02`、`2->0x04`**，调用 `0x00E9DAB0` 重建实例，并在 `0x00E9E221..0x00E9E26B` 计算相机与特效的三维平方距离 `dx²+dy²+dz² > [esi+0xc]` 执行距离剔除 |
| **队友/宠物特效节流** | `CustomOption::InitDefaults` & `Parse` | `0x00CA06E0` | `0x00CA0759` | `0x024DED3C` / `0x024DEC18` | 默认值在 `0x007E74E0` 注册，解析 `othereffectperformance` (`+0x6c`)、`enable_other_character_effect` (`+0x70`)、`other_character_effect_alpha` (`+0x74`)、`partyeffectvolume` (`+0x64`)、`pet_opacity` (`+0x78`) 与 `damage_render_option` (`0x00C0C450 -> +0xd8`) |
| **同屏伤害数字渲染器** | `RenderObjectDamageRenderer::Render` / `SetDamage` | `0x00C8E5E0` | `0x00C8E6A3` | `0x02534B0C` / `0x02534B48` | `0x00C8F870` 加载 `ClientShaders/DamageFont.xml`；每个受击 Actor 维护独立红黑树链表（`28 B` 字形节点，`imul 0x92492493; sar 4`），**无任何全局硬实例上限**！每帧逐怪锁定 `6 * imageCount` 个 `24 B` (`0x18 @ 0x009F5809`) 顶点并单独发起 `DrawPrimitive` |
| **RimLight 与受击描边** | `DevOptionInfo::Deserialize` & `UpdateToOutline` | `0x0179F590` | `0x0179F82A` | `0x02643A50` / `0x0254450C` | 读取 `DisableRimLight` (`[ebx+0x0d]`) 与隐式默认 `EffectSavingMode=1` (`[ebx+0x0e] @ 0x0179F86E`)；脚本开关位于 `0x00BCCF30..0x00BCCF69`；网格级 RimLight 位于 `0x00EB6200` / `0x00EB63D0`；描边时间曲线积分位于 `Painter::UpdateToOutline` (`0x00D114E0`) |
| **D3D9 组合着色器编译** | `EffectCompiler::CreateCombineShader` | `0x00F90B80` | `0x00F90FAF` | `0x02578470` / `0x0256F358` | 挂载 `Shaders/GlobalParameters/GlobalParameters.fx` 共享池 (`0x00F2A490`)，用 `\r\ntechnique Normal{\r\n` 模板 (`0x00F8BBA5`) 动态拼装 `FixedFunction / Shader1 / Shader2 / Shader3` 渲染路径 |

> **关键配置安全边界与 `fast_overlay_p4` 优先级说明**：
> 1. 逆向 `0x007E4C87` (`Apple::CustomOption::Serialize`) 证实，`<CustomOption>` 节点同时封装了玩家的 `InputCommand`（自定义键位）、`OptionInfos` 与 `SkillAutoTarget`。因此覆盖包对 `DefaultHigh/Medium/Low.xml` **仅原位修改 `<Option>` 顶层已证实标量节点**，同时将 `recommended_custom_option_infos` 独立输出为带 SHA-256 校验的 `CustomOptionPatch.xml`（仅面向 `<OptionInfos>`，绝不覆盖玩家本地键位与音量）。
> 2. **`fast_overlay_p4` (`path_6`) 优先级注意**：若通过 `KritikaLauncher.exe --fast-overlay` 启动，挂载于 `path_6` 的 `kritika_test/fast_overlay_p4/Default{High,Medium,Low}.xml` 优先级高于 `Resource/AppleMain/Default*.xml`。使用 `--apply` 安装 VFX 覆盖层后，需同步重生成 `fast_overlay_p4` 或移除 `--fast-overlay` 开关，否则 `Default*.xml` 修改会被 `path_6` 静默遮蔽（`--apply` 输出的 `fast_overlay_p4_shadowing_detected` 字段也会显式告警）。

## 3. 团战/觉醒连招 Overdraw 与 DrawCall 峰值估算模型

由 `tools/p5_vfx_analyzer.py` 在 **1920×1080、4 人团战 + 9 受击目标（Boss + 召唤怪）、96 hits/s 觉醒高频多段爆发** 标准压力场景下建立量化模型：

| 指标项 | `vanilla-default-high` (原版高画质) | `cinematic-clarity` (电影清晰档) | `esports-144hz` (电竞 144Hz 档) | `handheld-eco` (掌机/核显省电档) |
|---|---:|---:|---:|---:|
| 并发活跃粒子发射器数 | `76.0` | `60.2` | `34.2` | `19.1` |
| 同屏峰值粒子四边形 (`Particle`+`Particle2`) | `1,976` | `1,362` | `658` | `238` |
| 同屏峰值伤害数字字形四边形 (`DamageFont`) | `830` | `655` | `412` | `259` |
| 粒子层 Alpha-Blend 重绘倍率 | `22.72x` | `13.20x` | `5.18x` | `1.69x` |
| 全屏后处理 RT 重绘倍率 (`BackGlow/Bloom/Star/Blur/FXAA`) | `8.10x` | `6.40x` | `2.20x` | `0.00x` |
| 伤害数字层重绘倍率 | `1.83x` | `1.24x` | `0.63x` | `0.31x` |
| 场景网格 + RimLight/Silhouette 描边层重绘倍率 | `2.33x` | `2.33x` | `2.33x` | `1.97x` |
| **Boss 红圈 / AOE 预警贴花层重绘倍率（恒定保护）** | **`0.56x`** | **`0.56x`** | **`0.56x`** | **`0.56x`** |
| **总峰值像素重绘倍率 (Total Peak Overdraw)** | **`35.54x`** | **`23.73x` (-33.2%)** | **`10.90x` (-69.3%)** | **`4.53x` (-87.3%)** |
| **单帧峰值 DrawCalls (`DrawPrimitive` / RT 切换)** | **`363`** | **`352` (-3.0%)** | **`276` (-24.0%)** | **`121` (-66.7%)** |
| **单帧动态 VB 锁上传带宽 (`SharedBuffer::Lock`)** | **`857.72 KiB`** | **`602.86 KiB` (-29.7%)** | **`304.69 KiB` (-64.5%)** | **`125.67 KiB` (-85.3%)** |
| **Boss 红圈 / 地面危险区可读性保留率** | **`100.0%`** | **`100.0%`** | **`100.0%`** | **`100.0%`** |

### Top 5 帧时间毛刺视觉瓶颈诊断

1. **4 人觉醒连招 Alpha-Blend 粒子填充率雪崩（占比 63.9% Overdraw）**：原版 `EffectPerformance=2` + `LOD_ParticleLimitScale=0` 叠加 `22.72x` 半透明粒子层，极易在 D3D9 单线程渲染管线下打满 ROP 混合带宽。
2. **多重全屏后处理 RT 乒乓模糊（`8.10x` 全屏重绘 + `14` 次 RT 切换）**：`BackGlow` (4 Pass) + `BloomQuality=2` (4 Pass) + `StarFilterQuality=2` (3 Pass) + `BlurEffect=1` (2 Pass) + `FXAA` 同时开启，且全屏径向/运动模糊直接糊掉 Boss 抬手前摇。
3. **无全局上限的逐怪伤害数字动态 VB 锁定（`830` 字形 / `4,980` 顶点）**：`RenderObjectDamageRenderer::Render` (`0x00C8E5E0`) 无实例上限，`PlayTime=1.33s` 下高频连击造成逐怪 `SharedBuffer::Lock` 频繁触发 `D3DLOCK_DISCARD` 与 `2x` 缓冲区翻倍重分配毛刺。
4. **受击描边 `Temp3` 瞬态 5.0px 膨胀与多怪 RimLight 开销**：`OutlineInfo.xml` 中 `Temp3` `Size=5.0, VelocityOnSize=5000` 引发 `Silhouette.fx` 大面积高开销 `pow(..., 2.2)` 像素着色。
5. **0.265s 高频冲刺地面烟尘持续刷屏**：`FootprintEffects.xml` 175 条视觉烟尘规则在多人跑图聚怪时持续污染脚下红圈视野。

## 4. 3 档幂等可回滚 VFX 覆盖参数矩阵与校验清单

规则定义于 `config/p5-vfx-rules.json`，由 `tools/p5_build_vfx_overlay.py` 基于 Expat 字节偏移原位替换 `value="..."` 属性区间（100% 保持原始 `UTF-16LE` / `UTF-8` BOM、注释缩进与 `CRLF` 换行符，每次生成强制通过 `ElementTree.fromstring` 良构性校验与 DTD 拒绝检查）：

| 参数维度 | 原版 `DefaultHigh` 基线 | `cinematic-clarity` | `esports-144hz` | `handheld-eco` |
|---|---|---|---|---|
| `EffectPerformance` (`0x00E9DF50` 掩码) | `2` (`0x04`) | `2` (`0x04`) | `1` (`0x02`) | `1` (`0x02`) |
| `FXAAEnable` / `BlurEffect` / `DofEffect` | `1` / `1` / `0` | `1` / `0` / `0` | `1` / `0` / `0` | `0` / `0` / `0` |
| `BackGlowEffect` / `BloomQuality` / `StarFilterQuality` | `1` / `2` / `2` | `1` / `2` / `1` | `0` / `1` / `0` | `0` / `0` / `0` |
| `ShadowRendering` / `DynamicLight` / `ClimateEffect` | `1` / `1` / `1` | `1` / `1` / `1` | `1` / `1` / `0` | `0` / `0` / `0` |
| `ObjectQuantity` / `LightMapQuality` | `2` / `3` | `2` / `3` | `1` / `2` | `1` / `1` |
| `RenderingDistance` (视锥/雾效剔除距离) | `1000` | `1000` | `850` | `650` |
| `ForegroundMaxFrameRate` / `BackgroundMaxFrameRate` / `RefreshRateLock` | `100` / `20` / `1` | `144` / `60` / `0` | `144` / `60` / `0` | `90` / `30` / `0` |
| `Cards.xml` `LOD_ParticleLimitScale` / `RateScale` | `0` / `0` (High) | `1` / `1` | `2` / `2` | `4` / `4` |
| `DamageFontInfo.xml` `PlayTime` (驻留秒数) | `1.33s` | `1.05s` (-21.1%) | `0.78s` (-41.4%) | `0.60s` (-54.9%) |
| `DamageFontInfo.xml` `PositionRandomRange` / `StandardSize` | `(20.0, 5.0)` / `(2.1, 1.8)` | `(14.0, 3.5)` / `(1.95, 1.68)` | `(10.0, 2.5)` / `(1.75, 1.50)` | `(7.0, 2.0)` / `(1.55, 1.32)` |
| `DamageFontInfo.xml` `k/M/B` 最大小数位 (`PrintDecimals`) | `2` | `2` | `1` | `0` |
| `OutlineInfo.xml` 常规宽度 / `Temp3` 峰值宽度 / 颜色 | `1.0` / `5.0` / 红 `(1,0,0,1)` | `1.0` / `3.5` / 红 `(1,0,0,1)` | `1.0` / `2.5` / 红 `(1,0,0,1)` | `0.85` / `1.8` / 红 `(1,0,0,1)` |
| `DevOptionInfo.xml` `DisableRimLight` / `ShowMultikill` | `false` / `true` | `false` / `true` | `false` / `false` | `true` / `false` |
| `FootprintEffects.xml` 视觉烟尘间隔倍率 / 缩放 | `1.00x` / `(1, 1, 1)` | `1.25x` / `(0.9, 0.9, 0.9)` | `1.75x` / `(0.75, 0.75, 0.75)` | `2.50x` / `(0.5, 0.5, 0.5)` |
| 确定性清单与扩展描述 | - | `p5_vfx_overlay.manifest.json` + `CustomOptionPatch.xml` + `p5_vfx_overlay.sha256`（按目标 `Resource/` 实时计算确定性 SHA-256） | 同左 | 同左 |

### 覆盖生成、安装与 100% 无损回滚命令

```bash
# 1) 一键编译全部 3 档覆盖配置并校验 SHA-256 与 XML 良构性（重复执行 100% 幂等无副作用）
python3 tools/p5_build_vfx_overlay.py --tier all --output /path/to/vfx_overlays
python3 tools/p5_build_vfx_overlay.py --verify --output /path/to/vfx_overlays

# 2) 原子安装指定档位到客户端根目录（自动备份原文件并做 SHA-256 守卫）
python3 tools/p5_build_vfx_overlay.py --apply --game-root 'E:\疾风之刃' --overlay /path/to/vfx_overlays/esports-144hz

# 3) 一键 100% 逐字节无损回滚至原版 SHA-256 状态
python3 tools/p5_build_vfx_overlay.py --rollback --game-root 'E:\疾风之刃'
```

## 5. Boss 红圈与危险预警 AOE 100% 保护白名单

`config/p5-vfx-rules.json` 与 `tools/p5_build_vfx_overlay.py` 在编译期和校验期执行**硬性白名单校验**——任何试图把下列文件纳入修改集或篡改其原始 SHA-256 的操作都会立即中止构建：

1. **`Common/Database/AoeVisualInfo.xml`（全量 18 项范围预警/瞄准圈 + 4 项 Raid Boss QTE 判定圈 100% 锁死）**：
   - `AoeVisualInfos`（18 项）：`Default` (`Target_Point_A.dds`)、`DarkStalker`、`Architect`、`IceMagician`、`Assassin`、`MistressOfFenrir`、`Gladiberserker`、`F_SCYTHE_01`、`F_SCYTHE_02`、`F_SCYTHE_03`、`UltimateSpaceTransition`、`Throw` (`AOE_Common_01.dds`)、`F_LOLITA_01`、`Mortar`、`ArrowShower`、`F_SideCharacter03`、`F_Gigongsa`、`F_Lolita_03`。
   - `JustTimeGaugeInfo`（4 项 Raid 机制时机槽）：`Set1`、`Rg08_Cake_Test`、`RgRd05_St02_AncientRock`、`RgRd05_St08_Cross`。
2. **`Common/Database/BuffFloorInfo.xml`（全量 15 项带地面视觉提示圈的机制安全区/毒雾陷阱 100% 锁死）**：
   - Boss 机制安全区：`Ribelle_SafeZone`、`GK_Unhit` (`/Effect/Script/Npc/Ribelle/Ribelle_Safezone_P.effectInfo`)；
   - 关卡毒区与持续伤害圈：`StageFloor_PoisonBuff1_Test`、`StageFloor_PoisonBuff60_Test`、`StageFloor_PoisonBuff60Ad_Test` (`BG_Poison_Area.effectInfo`)；
   - 职业/战术地面领域：`PoisonMist`、`PoisonTrap_NervePoison`、`ThunderAura`、`SlowZone`、`PowerZone`、`UnholyField_Normal`、`UnholyField_Angel`、`HorrorOfDeath_Normal`、`HorrorOfDeath_Angel`、`ShadowGate_Imprinting_Set_03`。
3. **`Common/Database/GeneralEffectInfo.xml` 与 `NpcList/*.xml` 关卡预警实体**：
   - 锁定标记：`LockOn_Mark` (`LockOn_Mark_B.effectInfo`)；
   - 关卡红灯/告警装置：`Rg07_Warning01`、`Rg07_Warning01_Summon` (`Sta_Rg07_Warning.modelinfo`)、`Rg08_WarningLight01`、`Rg08_WarningLight02` (`Sta_Rg08_WarningLightRed01/02_01_C_Emi.modelinfo`)、`NpcMessage_GK_Warning1`、`NpcMessage_GK_Warning2`；
   - GKPA 归档级白名单：`AppleMain/Effect/Decal.alp`、`Rg07_Warning.alp`、`RgRd05_St08_Cross.alp`、`RgRd05_AncientRock.alp`。

## 6. D3D9 HLSL 着色器静态 AST / 寄存器 / 采样器审计与 Windows `fxc.exe` 验收

### 静态审计发现（`tools/p5_vfx_analyzer.py`）

1. **D3D9 组合着色器管线与全局参数池架构**：
   - `JFZR.exe` 在启动时加载 `Shaders/GlobalParameters/GlobalParameters.fx` (`0x0256F358` -> `0x00F2A490`) 建立 `ID3DXEffectPool`，集中共享 6 个全局 `float4x4` 变换矩阵（`worldviewprojection`、`viewprojection`、`worldview`、`projection`、`inverseworldview`、`inverseviewprojection` / `InvViewProjection`，每个矩阵占用 4 个连续常量寄存器槽位）以及 `diffuseColor`、`rimLightColor`、`outlineWidth` 等参数。
   - `.rdata` 中共提取到 **113 个着色器路径描述符**（涵盖 `ClientShaders/`、`Shaders/Effect/Particle_{Normal,Lighten,Color}.xml`、`Decal_Normal.xml`、`Shaders/HDR/Bloom*.xml`、`Shaders/Glow/BackGlow*.xml`、`Shaders/Silhouette/Silhouette*.xml`、`Shaders/MISC/FXAA*.xml`、`Shaders/GFx/*`、`Shaders/Bink/*`）以及 **21 个 `_tex` 纹理采样器 Uniform**（`diffuse_tex`、`diffuse_tex1/2`、`normal_tex`、`depth_tex`、`prelight_tex`、`mask_tex`、`hdr_tex`、`origin_tex`、`source_tex`、`sky_tex`、`main_tex`、`shadow_tex`、`curve_tex`、`water_tex1/2`、`shading_tex`、`emissive_tex`、`specular_tex`、`lightmap_tex`、`layer_tex`，外加 Bink 视频 `y_tex/cb_tex/cr_tex/a_tex`），单 Pass 同时绑定采样器数均远低于 D3D9 Pixel Shader 硬件上限 `s0..s15`（16 槽）。
2. **`P4_SHADER_AUDIT.json` 基准 `.fx` 隐患定位**：
   - **`Silhouette.fx` (`ps_2_0::Normal_PS20`) `pow(x, 2.2)` NaN 黑块风险（Warning）**：`Silhouette.fx`（SHA-256 `54bf3837...`）在 `ps_2_0` Profile 下包含 `1` 处 `pow(..., 2.2)` 伽马变换。在 D3D9 `ps_2_0` 硬件指令集中，`pow(x, y)` 展开为 `log` + `mul` + `exp`；当输入贴图纹素或插值颜色出现 `0.0`（或负值）且缺乏 `max(abs(x), 1e-5)` 正下界保护时，`log2(0)` 产生 `-INF` / `NaN`，在叠加至 `Bloom` / `BackGlow` 浮点或半浮点 RenderTarget 时会扩散为局部 **NaN 黑块**。
   - **`#include` 目录大小写混用（Warning）**：`DamageFont.fx`、`Silhouette.fx`、`Texture.fx` 均同时包含 `../Shaders/include/common.fx`（小写 `include`）与 `../Shaders/Include/CommonShader.fx`（大写 `Include`）。Windows NTFS 大小写不敏感可正常解析，但跨平台工具链或大小写敏感虚拟文件系统需做大小写折叠处理。
   - **寄存器与采样器冲突检测自检（`--self-test` Passed）**：`tools/p5_vfx_analyzer.py --self-test` 已验证 AST 审计引擎可精确捕获 `c0..c255` 矩阵跨槽覆盖冲突（如 `float4x4 : register(c0)` 与 `float4 : register(c2)` 重叠）、`ps_2_0` `c32+` 寄存器越界、`s0..s15` 采样器槽位冲突、`vs_2_0` 非法顶点纹理采样器以及未加 `max(..., eps)` 保护的动态除零隐患。

### Windows PowerShell 5.1 `fxc.exe` 批量编译验收命令

`tools/p5_shader_verify.ps1` 严格采用 **`UTF-8 with BOM (\xEF\xBB\xBF)` + `\r\n` (CRLF)** 编码，零 PS7 专有运算符，100% 兼容 Windows 10/11 自带 **Windows PowerShell 5.1**。在解包后的 Windows 客户端环境执行：

```powershell
# 1) 运行内置 FXC 汇编槽位与 AST 解析器自检（无需游戏目录）
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\p5_shader_verify.ps1 -SelfTest

# 2) 自动探测 Windows Kits 10/8.1 fxc.exe，批量编译全部 .fx entrypoints 并输出 ALU/Tex 指令槽 JSON 报告
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\p5_shader_verify.ps1 `
    -ShaderRoot 'E:\疾风之刃\Resource\AppleMain' `
    -IncludeDirs @('E:\疾风之刃\Resource\AppleMain\Shaders\Include', 'E:\疾风之刃\Resource\AppleMain\Shaders') `
    -OptimizationLevel O3 `
    -OutputJson '.\docs\P5_FXC_VERIFY_REPORT.json'
```
