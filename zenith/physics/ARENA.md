# 双人练习时间轴：接线和判定边界

【模块职责】本地双席位练习，包含受限历史几何判定、共享顿帧和可重算纠错。
【上游入口与下游输出】房间所有者提交已验明归属的 60 Hz 输入，查询小端只读快照作为显示或回放来源。
【线程模型与不变量】单房间单写者。两个正整数 UID 在整局固定，不能换席、合并或重复使用旧局修正。
【安全修改指南（供人类与轻量 AI 阅读）】任何判定或布局变化同步修改两端并跑四路对账。不要把练习规则当作原游戏协议或正式技能表。

## 服务端接线

Java 21 类型是 `org.jfzr.pvp.arena.DuelTimeline`；无需数据库、网络库或 JNI。每个真实练习房间持有一个对象，由房间单写者维护。先验证席位和来自房间的动作授权，再将本地测得的时间采样传给 `input`。**本模块不认证请求，不解析客户端载荷，不扣写账户，不发放物品。** 不可把传入的 UID 或延迟值直接当作已授权事实。

```java
DuelTimeline time = new DuelTimeline(firstUid, secondUid);
byte[] wire = new byte[DuelTimeline.BYTES];
int left = DuelTimeline.input(1, 0, DuelTimeline.SKILL, 220, 50);
int right = DuelTimeline.input(0, -1, DuelTimeline.DODGE, 90, 30);
if (!time.advance(left, right) || time.snapshot(wire, 0) != wire.length) {
  throw new IllegalStateException("cannot produce a practice frame");
}
```

- `advance(int firstInput,int secondInput)` 固定增加一帧，不能用墙钟零头直接积分。首个输入对应第 1 帧；第 0 帧是绑定后的初态。零字为静止。若上游采用漏帧预测，保存原始动作、预测来源与真实接收顺序，不得将预测记作确认。
- `correct(long tick,long uid,int input)` 只替换指定时刻该席位的字，重新执行到当前帧，返回后 `tick()` 不变。允许范围是 `max(1, current-9)..current`，包含 9 帧前边界。拒绝未来、过期、零帧、错误主人和非法输入。零字也可作为合法修正。重复提交同一修正不叠加伤害。确定是可信修正后再调用；不是所有已确认动作都应允许改写。
- `history(long tick,byte[] dst,int offset)` 允许 `max(0,current-31)..current`。成功写 304 字节并返回 304，失败返回 0；`snapshot` 读取当前。若交给异步发送者，复制已读帧或交接独立缓冲，不复用未归还的数组。
- 复算后只发布最终状态，丢弃修正起点之后旧显示事件；带帧号去重，**不可在重演途中再结算外部副作用**。依赖不可撤销结果的上游必须等待窗口封口。需要跨房间持久化回放时，保留初始席位、规则版本和逐帧输入；当前输出快照不是包含全部历史的可装载存档。
- 上限为 24 小时的 60 Hz 单房间。达到上限时 `advance` 返回 false；任一 HP 清零后只记录输入及帧号，不再发起新交互。局终、离线和换席由宿主释放时间轴，不能把下一局绑定到原实例。

## C++20 入口

包含 `engine_physics_next/zenith_bridge.h`，使用 cdecl。库中独立的 `kpu_duel_*` 导出与既有 `KpuPhysicsV1` 表共存，未改变旧表布局。不要把表尾当作房间指针。

1. `kpu_duel_backends()` 位 0、1、2 分别是标量、SSE2、AVX2。用 `kpu_duel_create(first,second,mode)` 指定编号而非掩码。不支持时返回空，不自动替换。若宿主另选标量，须记录实际选择。
2. `kpu_duel_step(room,left,right)`、`kpu_duel_correct(room,tick,uid,input)` 成功返回 1，拒绝返回 0。调用者维护已成功提交帧数。UID 范围为 1..2⁶³−1，JSON 消费者避免通过低精度数字中转。
3. `kpu_duel_history(room,tick,dst,bytes)` 写入独立、可写且不少于 304 字节的缓冲。最后由同一所有者调用一次 `kpu_duel_release(room)`。不要共享悬空指针或重复释放。
4. 所有相关 C++20 单元均用 `-ffp-contract=off -fno-fast-math -fno-associative-math`，i686 另用 `-msse2 -mfpmath=sse -mno-rtd`。x86 计算中恢复标准 MXCSR，退出还原宿主现场。Java 21 开方只用 StrictMath。标量是算法后端；该 i686 构建本身仍需 SSE2 基线，不等于在任意老机器或 Windows XP 上运行过。

## 输入字与状态

- 无符号 32 位输入：位 0..1 为 x，2..3 为 z，每轴 0/1/2 对应 0/+1/−1。位 4..7 是按钮，按钮值 1=技能、2=闪避、4=格挡、8=受身。位 8..18 是 RTT 毫秒 [0,2000]，位 19..25 是插值毫秒 [0,100]，高位须清零。Java 的 `input` 接受有符号轴和未移位的按钮位，拒绝非法数据。持有型按钮由宿主决定逐帧状态，本模块不会自行合成按键边沿。
- 回溯帧数为 `min(current,9,floor((RTT+2×插值)×60/2000))`，不会借取第十帧。沿每个已记账相对运动线段先裁掉竖直分离区间，再求水平最近点。范围内已生效闪避或格挡优先；受身重置切断旧几何。**这是练习室竖直体与圆形区域，不是原版逐骨骼 OBB，也不能替代职业碰撞实测。**
- 有效交互后发起方暂停 3 帧、对方 5 帧，均不推进动作、速度、位置和重力；重叠暂停取较大值。单套累计不超过初始 10,000 HP 的 35%。损失超过 28% 或连击数超过 10 且槽满，可主动受身，冷却 2,700 有效帧，单局最多两次。练习初态与数值只用于这套规则。
- 状态为小端 DUL1：偏移 0 是 4 字节 ASCII 标记，4 是无符号 64 位帧号，12 开始为九个无符号 32 位计数：接触、非零摩擦、释放、得分、闪避或格挡、暂停角色帧、受身、封顶、触边。
- 偏移 48 和 176 为双席位各 128 字节：UID 为 u64，然后是 x,z,y,vx,vz,vy 六个 IEEE 754 binary64，再按顺序存 18 个 u32：HP、MP、动作帧、闪避剩余、格挡剩余、霸体级别、暂停剩余、技能冷却、闪避冷却、连段、单套损失、连段有效期、受身槽、受身冷却、受身次数、当帧事件、回溯帧数、输入字。事件位从低到高依序为暂停、释放、回避成功、得分、受身、封顶。
- 规范哈希覆盖全部 304 字节，含双席位身份和输入字，故不同输入的哈希差异不一定代表位置或得分变化；必须同时核对计数和具体状态。

## 独立复核

从客户端根目录执行，使用新目录且保证空间充足：

```sh
python3 -B tools/zenith_physics_tests/arena_check.py --server /path/to/server --output /path/to/new-run
python3 -B tools/zenith_physics.py duel --library /path/to/new-run/libkritika_physics_next.so --input /path/to/new-run/practice.json
```

命令输入为 `uids`、`frames` 数组及可选 `backend`（scalar/sse2/avx2），帧数组每项为两个已编码的字。可选 `corrections` 每项包含 after、tick、uid、input。上游联调前核对 receipt、frames、properties、timings 与实际输入哈希。该复核启动独立进程，对比四路逐帧原始字节，另编无向量路径；未使用真实账号、客户端进程或远程会话。动态库导出、房间服务接线、网络端到端、目标设备实机应分别列证。
