# 五期 S07：客户端硬核打击感、JFZR.exe 原生回调逆向与 Lua 5.1 多刷行为仿真报告

**报告日期**：2026-12-09  
**负责模块**：`kritika123`（客户端动作语义规则、PE32 只读逆向与真实 Lua 5.1 60/144/240Hz 状态机测试台）  
**关联服务端报告**：`kritika_zero/docs/P5_COMBAT_TOUGHNESS_SERVER.md`

## 一、审核边界与基线说明

1. **只读逆向与零资产污染**：全部逆向与数据提取针对本地 `JFZR.exe`（PE32，`ImageBase = 0x00400000`，SHA-256 `89c09408c06ae749b5a3cfa353d476869e3c870f6c71744cdabab2e5ad5b2cd9`，与 `kritika_zero/docs/TRACK1_COMBAT_VA_SPEC.md` 完全一致）、只读 SQLite URI `file:/var/tmp/kritika_work/runtime/jfzr.db?mode=ro`、`/var/tmp/kritika_work/runtime/Resource/` 及 KRITIKA Zero `Sdb/*.db?mode=ro`。未修改任何原始二进制或既有四期文件。
2. **闭环四期遗留项**：本阶段补齐了 `PHASE4_COMBAT_FEEL_REPORT.md` 披露的三项核心未完成证据：
   - 以 `JFZR.exe` `.text` / `.rdata` 真实 RTTI 虚表与 x86 反汇编闭环证明 `CameraShake` 结束归零与 `CameraMove` / `BlendingCamera` 拉近回弹回调；
   - 以多维机械 AST 特征向量替代动作名正则猜测，完成全部 32 份 `Action/Player/*.xml`（3,130 条玩家动作）与 1,920 份怪物/Boss 动作表（105,703 条动作）的精确五分类与毫秒级声明式规则构建；
   - 在真实 `/usr/bin/lua5.1`（官方 `Lua 5.1.5`）上实跑 `60Hz / 144Hz / 240Hz` 行为级状态机与原版 `VerifyHit.lua` 联动仿真（非仅 `luac -p` 语法检查）。
   - 本报告结论为 Linux 沙盒二进制静态证据与真实 Lua 5.1 状态机数值/行为仿真结论，不夸大为 Windows DirectX 实机视觉渲染验收。

## 二、`JFZR.exe` 原生震屏、镜头回弹、顿帧与取消窗口 VA 逆向证据

由 `tools/p5_pe_camera_hitstop_re.py` 使用 `pefile` + `capstone` 动态解析 MSVC 32-bit RTTI（`TypeDescriptor -> CompleteObjectLocator -> VTable`）与源码断言锚点：

### 2.1 核心类 RTTI 与虚表地址总表

| 引擎子系统 | C++ 完整类名 | TypeDescriptor VA | COL VA | 主 VTable VA | 虚函数槽数 |
|---|---|---:|---:|---:|---:|
| 镜头震动实例 | `AllM::Scene::Effect::Camera::CameraShake` | `0x02DE4388` | `0x027D6AB4` | `0x02578894` | 31 |
| 镜头震动配置 | `AllM::Scene::Effect::Camera::CameraShakeData` | `0x02DD0F40` | `0x027CB30C` | `0x0255D7FC` | 6 |
| 动画镜头轨迹 | `Apple::Client::Camera::AnimationCameraMove` | `0x02D9B958` | `0x027AEF28` | `0x0253EFC8` | 4 |
| 镜头平滑混合 | `Apple::Client::Camera::BlendingCamera` | `0x02DA5034` | `0x027B2E04` | `0x025448E0` | 4 |
| 镜头特效轨道 | `Apple::Client::Camera::AnimationCameraEffect` | `0x02DA4EEC` | `0x027B2D28` | `0x025448AC` | 3 |
| 默认 TPS 镜头 | `Apple::Client::Camera::ThirdPersonCameraMove` | `0x02DA4FFC` | `0x027B2DBC` | `0x025448D4` | 1 |
| 镜头系统门面 | `Apple::Client::Systems::CameraSystem` | `0x03053840` | `0x028EA818` | `0x026ABD1C` | 5 |
| 顿帧控制器 | `Apple::Client::Controllers::FreezeControllerImpl` | `0x02D34F0C` | `0x02778828` | `0x0250783C` | 6 (+5) |
| 输入与取消控制器 | `Apple::Client::Controllers::ActionCommandControllerImpl` | `0x02D343D8` | `0x027780E0` | `0x02505EDC` | 19 (+5) |

### 2.2 四大核心机制反汇编证明

1. **`CameraShake` 生命周期与终点偏移归零证明（闭环四期遗留项 #1）**
   - `CameraShake::Play`（`0x00F97360`，VTable slot 7）：重触发时跳转至 `0x00F973EB` 执行 `fldz; fstp dword ptr [esp]; call dword ptr [edx+0x38]`（调用 slot 14 `0x00F972F0` 将震动相位时间归零重播），首次触发调用 `CameraShakeMixer::AddShake`（`0x00F3E820`）。
   - `CameraShake::Stop`（`0x00F97410`，VTable slot 11）：解绑时调用 `CameraShakeMixer::RemoveShake`（`0x00F3E6C0`）移除活跃指针。
   - `CameraShake::Update(float dt)`（`0x00F97570`，VTable slot 23）：以 `dt * [esi+0x160]` 推进累计时间 `[esi+0x108]` 并与持续上限 `[esi+0x158]` 比较，到期后在 `0x00F9762A` / `0x00F976EF` 清零活跃标志 `[esi+0x14e]` 与 `[esi+0x14d]`。
   - `CameraShakeMixer::EvaluateAndZeroEndpoint`（`0x00F3E8B0`）：每帧遍历活跃震动列表并调用 `0x00F97A10` 检查活跃态；一旦全部震动到期或解绑，在 `0x00F3E914..0x00F3E942` 将混合器激活位 `[esi+0x14]` 从 `1` 置 `0`，并构造零偏移空指令对象（`mov dword ptr [ebp-0x60], 0x025713C0; mov dword ptr [ebp-0x5c], 0`）提交至 `SceneCamera` 虚表 `+0x4C`，强制将镜头微震残余位移归零。

2. **`CameraMove` / `BlendingCamera` 终点回弹证明**
   - `CameraManager::SetCameraMove`（`0x00C9B050`）与 `CameraSystem::CameraMove`（`0x01E18B80`）负责挂载特写镜头。
   - `AnimationCameraMove::Update(float dt)`（`0x00CD95A0`）在动画时间到达 `[esi+0x20]` 时置 `[esi+0x28] = 0`，回调 `CameraManager::AnimationCameraFinishedProcess`（`0x00C9B740`）。
   - `BlendingCamera::UpdateBlend(float dt)`（`0x00D179A0`）与 `InterpolatePoseAndFov`（`0x00D17920`）按 `t = clamp(elapsed / EndBlendingTime, 0.0, 1.0)` 插值姿态与 FOV（`[esi+0x28]`），当 `elapsed >= EndBlendingTime`（SDB 字段 `EndBlendingTime` 解析位于 `0x006D2FA6`）时置 `[edi+0x24] = 0` 并回调 `CameraManager::BlendingCameraFinishedProcess`（`0x00C9B2E0`），切回默认 `ThirdPersonCameraMove`。

3. **`HitStop` / `FreezeFrame` 高刷帧率无关计时与清零复位逻辑**
   - C++ 原生 `FreezeControllerImpl::Freeze`（`0x009E68A0`，源码 `Controllers\FreezeControllerImpl.cpp:183`）登记冻结目标。
   - C++ 原生 `FreezeControllerImpl::Update(float dt)`（`0x009E5BF0`）在 `0x009E5C2E` 执行 `fld dword ptr [ebp+8]` 加载连续浮点秒 `dt`（而非按帧计数递减），累加已过时间 `[esi+0x10] += dt`、扣减剩余冻结计时 `[esi+0x0c] -= dt`，并在 `0x009E5C79` 与双精度 `0.0`（`qword ptr [0x024805C8]`）比对到期解冻（`Unfreeze` `0x009E5FC0`）。
   - `FreezeControllerImpl::ResetFreezeTimer`（`0x009E5B60`）在 `0x009E5B80` 执行 `fldz; fstp dword ptr [eax+0x20]` 强制将目标剩余顿帧清零；`ClearAll`（`0x009E7290`）在转场/重置时销毁整棵红黑树。
   - 根因定位：C++ 底层计时器本身基于 `float dt`，高刷 `144/240Hz` 顿帧卡死源自投射物多段命中在每个子帧高频重入 Lua 状态脚本 `HitFreezeForProjectile_OnUpdate` 刷新 `IsProjectileHitFreeze = "true"`，因此必须在 Lua 状态层施加毫秒级上限（Duration Cap）、重入冷却门限（Retrigger Cooldown）与子帧边界速度插值。

4. **`ActionCancel` 输入缓冲与 Lua 5.1 `ChangeAction` C API 绑定**
   - `ActionCommandControllerImpl::ActionCommand`（`0x009D1500`，`Controllers\ActionCommandControllerImpl.cpp:167`）与 `EvaluateBufferedCommands`（`0x009D0200`）维护输入缓冲队列 `[esi+0x70..0x94]`，在当前动作时间进入 SDB `LinkedActions`（解析点 `0x01542703`）的 `[StartTime, EndTime]` 区间且满足 `ChangeTime`（`0x015424A3`）与 `ChangeActionBound`（`0x006C4C38`）时，经 `SetNextActionData`（`0x009CCD20`）调用 `ActionControllerImpl::SetTargetAction`（`0x009E46D0`）；空中取消由 `AirControllerImpl::Cancel`（`0x009C7B20`）处理。
   - Lua 5.1 C API 注册点：
     - `ClientLogic` 注册表初始化 `0x00C81CB0`：`0x00C81CD2` 处绑定 `"ChangeAction"` -> `Apple::Client::Script::LwClientLogic::SetTargetAction`（`0x00C80780`）；
     - `LwClientActor` 注册表初始化 `0x00C8C9C0`：`0x00C8C9DB` 处绑定 `"ChangeAction"` -> `Apple::Client::LwClientActor::SetTargetAction`（`0x00C89F80`），同表绑定 `"OverrideCommand"`（`0x00C85260`）与 `"ClearOverrideCommand"`（`0x00C854B0`）。

## 三、全 32 职业动作语义分类器与毫秒级声明式规则引擎

`tools/p5_action_semantics.py` 摒弃动作名字符串通配猜测，完全依据 `PlayTime`、`State(CreateProjectile*)` 关联 `Projectile` 攻击盒段数与 `MaxReHitCount`、`SuperArmorCrashOverrideInfo`（144 项破霸体技能）、投射物 `AtkType`（`RISE`/`BOUNDDOWN` 浮空 vs `DOWN`/`NPC_STRONG` 击倒）、`Jump` 物理节点、`SetStance(AIR)`、`SetShieldState(UNHITABLE)` 无敌时长、`Skill` 表 `Cooldown`/`ConsumeMp`/`ConsumeNp`/`IsEscapeSkill`/`IsAwakeningSkill`/`IsDeadlySkill` 及特写镜头属性进行机械特征分类，输出 `config/p5-action-combat-rules.json`：

| 动作语义类别 | 全表动作数（32 职业 XML） | 活跃战斗/闪避动作数 | HitStop 上限 (ms) | 重入冷却 (ms) | Dash-Cancel 开放比例 / 保护 | 基础地面 / 浮空硬直 (ms) |
|---|---:|---:|---:|---:|---|---:|
| `light_combo`（轻连段） | 1,382 | 384 | 34.0 | 55.0 | `58%`（末段攻击盒后 `>=25ms`） | 280.0 / 340.0 |
| `heavy_breaker`（重击破甲） | 647 | 570 | 66.0 | 65.0 | `68%`（末段攻击盒后 `>=35ms`） | 480.0 / 520.0 |
| `launcher_aerial`（浮空追击） | 402 | 381 | 50.0 | 60.0 | `62%`（末段攻击盒后 `>=30ms`） | 420.0 / 560.0 |
| `iframe_dodge`（无敌闪避取消） | 129 | 129 | 0.0 | 0.0 | `0~260ms` `UNHITABLE`，`220ms` 柔化 | 0.0 / 0.0 |
| `ex_ultimate`（觉醒/EX 终结技） | 570 | 433 | 80.0 | 75.0 | `84%`（末段攻击盒后 `>=60ms`） | 620.0 / 680.0 |
| **合计** | **3,130** | **1,897** | — | — | **覆盖 32/32 份职业表** | — |

同时完成 1,920 份怪物/Boss 动作文件（共 105,703 条动作定义、16,421 条投射物、KRITIKA Zero SDB `ActionList.db` 125,210 行交叉核对）及精英/领主原生 `ToughnessGauge` XML 锚点的只读审计。构建管线通过 `BytePreservingXmlEditor` 保持 UTF-16LE BOM（`0xFF 0xFE`）、注释与 CRLF 字节跨度不变，实测双次 `build`、`apply`、`rollback` 100% 幂等且对篡改文件 Fail-Closed 拒绝覆盖。

## 四、真实 `/usr/bin/lua5.1`（60 / 144 / 240Hz）行为级状态机仿真结果

`tools/p5_lua51_behavior_harness.py` 直接拉起 `/usr/bin/lua5.1`（`Lua 5.1.5`）加载原版 `VerifyHit.lua` 与 `combat-feel-hit-freeze.lua`，在 `60Hz`（`16.67ms`）、`144Hz`（`6.94ms`）、`240Hz`（`4.17ms`）下完成四项核心行为验收：

1. **高频连击 HitStop 重入与子帧边界速度插值**：6 段高频脉冲连击（含冻结期内重叠命中与冷却期内命中）+ 500ms 逐帧洪水重触发压力测试下，三个刷新率**零死锁**（结束后 `Flag == "false"`，`RemainingFreeze == 0`，`AttackSpeed == 1.25` 完整恢复）；原版离散回调单次平均冻结跨刷新率偏差为 `4.1667 ms`（`< 1 帧`），P5 子帧边界速度插值状态机跨 `60/144/240Hz` 累计有效冻结总时长偏差为 **`0.000000 ms`**。
2. **收招硬直 Dash-Cancel 打断与原版 `VerifyHitType` 无敌帧判定**：前摇期（`200ms`）过早输入不会提前打断攻击盒；收招预输入（`580ms`，`135ms` 输入缓冲内）与窗口内直按（`700ms`）均在 `670ms` 取消点精确切入闪避并置 `ShieldState = "UNHITABLE"`，`260ms` 无敌窗口内调用原版 `VerifyHit.lua :: VerifyHitType` 受击率 `0%`，窗口结束后立即恢复正常受击判定。
3. **浮空连段重力衰减与 `320ms` 落地保护**：连续空中追击触发重力倍率按 `1.0 + 0.14 * n` 递增至上限 `2.4x`、浮空硬直指数衰减，空中姿态下原版 `VerifyHitType` 正确拦截 `MIDDLEONLY` 招式；落地瞬间切入 `DOWN + UNHITABLE` 落地保护 `320ms`，100% 免疫倒地无限扫地（OTG）重拾，保护结束后恢复 `STAND`。
4. **Boss 转阶段霸体清理与 5 档难度 AI 梯度单调性**：Boss 破韧冻结状态下跨入 `50% HP` 二阶段时，原子解绑顿帧、清空 `Stun/Bleed` 减益、回满 `3000` 韧性槽并开启 `1000ms` 转阶段无敌保护；五档难度（`NORMAL / CHALLENGE / MASTER / HELL / HERO`）在真实 Lua 5.1 中实测进攻欲望严格单调递增（`0.48 < 0.55 < 0.61 < 0.65 < 0.68`），有效攻击冷却严格单调递减（`2341.46ms > 2096.44ms > 1815.98ms > 1550.39ms > 1380.26ms`，三刷新率偏差 `< 0.01ms`）。

## 五、复现命令

```bash
# 1. JFZR.exe 只读 PE32 + Capstone 逆向校验
flock /var/tmp/kritika_work/.heavy.lock env PYTHONPATH=/var/tmp/kritika_work/pydeps \
  python3 /var/tmp/kritika_work/repos/kritika123/tools/p5_pe_camera_hitstop_re.py --verify

# 2. 全 32 职业动作语义分类与幂等构建/回滚自检
python3 /var/tmp/kritika_work/repos/kritika123/tools/p5_action_semantics.py generate --verify

# 3. 真实 /usr/bin/lua5.1 60/144/240Hz 行为状态机仿真
python3 /var/tmp/kritika_work/repos/kritika123/tools/p5_lua51_behavior_harness.py
```
