// 【模块职责】列出供本地引擎直接调用的物理步进函数。
// 【上游入口与下游输出】由 zenith_bridge.h 在 C 链接块引入，返回 1 表示成功，0 保持输入。
// 【线程模型与不变量】无隐式单例；数组使用 double，速度、冲量顺序均为法向、切向一、切向二。
// 【安全修改指南（供人类与轻量 AI 阅读）】修改形参须同步桥源码、注册表与独立 ABI 测试。
int kpu_contact_step(const double *velocity, double step_mass, double friction, double *impulse);
// state = (qw,qx,qy,qz, Lx,Ly,Lz)，L 为体坐标角动量；principal = (Jx,Jy,Jz)。
int kpu_rotation_step(double *state, const double *principal, double seconds);
// 调用者提供不重叠、至少 width * height 个单元的工作区；网格按 z 行 x 列排列。
int kpu_water_step(KpuWaterCell *grid, uint32_t width, uint32_t height, double spacing, double seconds,
                   KpuWaterCell *scratch, uint32_t capacity);
const KpuPhysicsV1 *kpu_register_v1(uint32_t abi, uint32_t bytes);
// 独立可选导出：不改变 v1 表尺寸。present 为 width * height 字节，各项只接受 0 或 1。
int kpu_water_region(KpuWaterCell *grid, uint32_t width, uint32_t height, double spacing, double seconds,
                     KpuWaterCell *scratch, uint32_t capacity, const uint8_t *present);
// 查询八行整倍数、稠密区域的分派能力；其余区域逐行标量推进。
uint32_t kpu_water_lanes(void);
