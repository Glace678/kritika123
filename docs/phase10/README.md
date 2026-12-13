# Phase 10 客户端：复核入口

基线 `Glace678/kritika123@4b4a919868917f8e1240dc0219d9cd5eaffd2743`。不替换原游戏二进制、不把用户原始角色、地图、数据库或密钥写入仓库。

- [网格、误差界、贴图滤波数学证明和复跑命令](assets/TASK6_MATH_AND_REPRODUCTION.md)
- [C++ / C ABI / Java 21 FFM 核验记录](../../engine_physics_next/READABILITY_VERIFICATION.md)

## 可读性门禁：复跑与口径

从仓库根目录、包含基线提交的 Git 检出树执行：

```sh
python3 -m pip install -r tools/readability-requirements.txt
python3 tools/test_readability_lint.py
python3 tools/readability_lint.py
```

- 需要 Python 3.11+、Tree-sitter 各语言解析器，以及可运行的 PowerShell。缺基线时请先取完整提交，或传入独立原树 `--reference PATH`。缺解析器或缺基线不能冒充通过。测试不会执行被扫描的脚本。生成的 [逐文件报告](../../READABILITY_AUDIT.json) 包含原树和工作树、起始行、遗失文件、检查项、退出码。
- **验收用语法树，不靠文本命中。** 工作树由 Git 已跟踪文件及非忽略新增文件组成；不按文件大小、测试目录或问题个数筛选。语法范围：Java、C#、JS、C++（cpp/h/hpp）、Python、PowerShell；CMD 校验 ASCII/CRLF。包括工具、测试和门禁自身，不将第三方二进制与原厂只读资源解释成源码。
- `brief_line_census` 独立复现任务书中的物理行口径。它是根据原始统计反推的**一种可复现方法**，不是声称拥有原统计脚本：去除带引号文本并跳过整行注释，计算同一行出现两对问号与冒号的行，另统计非 for 头、含两个以上分号的行，分别列出全部文件和至少三行的集中项。这个指标会把并列条件计成嵌套，也会漏掉跨行项；**语法门禁绝不沿用三行门槛**。对于受审核验，一行一条也会失败。
- 真门禁统计每一个被嵌套的条件节点；压缩行为物理行去重。C 系检查控制体大括号/换行、标识符与二元运算符间距等；Python 使用 AST 和 tokenize，拒绝多生成器/嵌套列表推导、压缩函数体、同排分号。函数按有代码 token 的物理行计，不给空白、纯括号、注释计行；最长 60 行，控制流最长四层。行宽上限 115，排除 SQL、URL、注释。PowerShell 还使用官方解析器与禁用语法 token 检查、BOM/CRLF 校验。
- 结构化报告不代替代码评审。业务对象名称检查限可识别的有类型对象；数学变量、隐式类型、嵌入脚本、注释表达和所有边界语义，不能只靠词法断言“完美可读”。负对照检查了换行/括号嵌套、注释字符串与循环头、缺文件、未加大括号、超长超深、非法语法与错误编码。

原口径 92 个文件：双条件行 7（3 文件），集中挤行 350（26 文件）。更宽的全语言语法门禁在原树还看到 C++、Python 跨行节点等，数目不同，不应混为一谈。

## 本次实跑范围

1. Roslyn 指定 Microsoft .NET Framework 4.0 Reference Assemblies，`/nostdlib /langversion:5 /platform:x86 /warnaserror`，两个 GUI 程序均生成 Intel i386 PE32。Mono 隔离测试访问本机 Java 实验库：9 个视图、2 个事件、6 个修订、恢复与退出。对照启动器配置、热阈值、GPU 档位；三个 PowerShell 内嵌 C# 片段重编译的前后 DLL 字节相同。修复旧测试对只读 Practice 属性的初始化，未改变生产权限。
2. PowerShell 运行 `tools/test-overlay.ps1`、`tools/p9_bench_thermal_ab.ps1 -SelfTest`、`tools/bench-client-perf.ps1 -SelfTest`。新检出验证 19 个脚本、安装、回退、校验失败保护及 XML 恢复。`Run-Trial` 独立提取进程筛选、峰值记录、采样与报告，16 个离线合成报告前后相同，此项不启动游戏、不采集真实计时。
3. `python3 tools/p9_client_checks.py "$COMBINED_KIT" "$OUT"` 验证 32 职业、两次叠加层、天气和着色器源。原工作室测试包括本机 HTTP / JSON / GLB，Node 比较前后 300 次姿态与 300 帧波纹缓冲区。严禁拿 Linux 下的源级验证代替 FXC 或用户的游戏渲染回归。
4. 两份真实角色上装，三个目标简化比例，连同原始级别共 8 个 GLB 全部回读。对比滤波使用两张注明来源的 CC0 实物样本，另有合成高频对抗样本；最后者在 8× 档反而退化，保留原始结果。Hausdorff 给出连续表面可证上下界，并非任意网格解析精确值。

**仍需人工验证：** Windows PowerShell 5.1 本体、XP 至 11 各系统 GUI、关联驱动与分辨率、PresentMon、真实启动/退出、GPU/FXC、完整原始 DDS 库及引擎内角色表现。Linux、Mono 和纯数值测试不覆盖这些项。
