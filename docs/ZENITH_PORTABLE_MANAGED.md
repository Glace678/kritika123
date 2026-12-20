# 在 Debian 验证两份自有托管 Windows 构建

【模块职责】使用隔离 Mono 与 .NET Framework 4.0 参考程序集交叉编译，实际检查托管 PE 头与导入。
【上游入口与下游输出】只读双仓已有 C# 源码；产生新目录的自有 EXE 及可独立比较的 SHA。
【线程模型与不变量】顺序构建，不过原版启动路径，不向系统全局安装，不改变协议或角色档案。
【安全修改指南】先验证发行版官方软件包签名/索引，不把兼容 PE 静态导入当成实机运行。

需要一份从官方 Debian stable 已核对软件包解出的 Mono 文件树。当前实测为
Mono 6.12.0.199，编译器执行用 4.5 Mono 宿主，编译引用显式来自 4.0-api。
使用全新的 `OUT`，`MONO_ROOT`、`CLIENT`、`SERVER` 指各自已核工作路径：

```bash
set -euo pipefail
mkdir -- "$OUT"
mono_lib="$MONO_ROOT/usr/lib/mono"
export MONO_PATH="$mono_lib/4.5" MONO_CFG_DIR="$MONO_ROOT/etc" MONO_GAC_PREFIX="$MONO_ROOT/usr"
compiler=("$MONO_ROOT/usr/bin/mono-sgen" "$mono_lib/4.5/mcs.exe")
flags=(-noconfig -nostdlib -langversion:5 -platform:x86 -target:winexe -optimize+ -warnaserror
  "-lib:$mono_lib/4.0-api" -r:mscorlib.dll -r:System.dll -r:System.Core.dll
  -r:System.Windows.Forms.dll -r:System.Drawing.dll)
"${compiler[@]}" "${flags[@]}" -r:System.Management.dll -r:System.Xml.dll \
  "-out:$OUT/KritikaLauncher.exe" "$CLIENT/kritika_test/tools/KritikaLauncher.cs"
"${compiler[@]}" "${flags[@]}" -r:System.Web.Extensions.dll \
  "-out:$OUT/KritikaGM.exe" "$CLIENT/gm_app/KritikaGM.cs"
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$SERVER/tools" python3 - "$OUT" <<'PY'
import json
from pathlib import Path
import sys
from zenith_windows_imports import inspect

root = Path(sys.argv[1])
for name in ("KritikaLauncher.exe", "KritikaGM.exe"):
    print(json.dumps({"name": name, **inspect(root / name, managed=True, objdump="objdump")}, sort_keys=True))
PY
```

两次在新目录编译，文件逐字节相同。两份均为 PE32 x86、OS 4.0、
子系统 4.0，仅原生静态导入 `mscoree.dll!_CorExeMain`，XP 后新增静态导入为零。
这是托管交叉构建与静态核查，不证明动态 P/Invoke 或运行期依赖，不含原生桥 DLL，
也没有在 Wine、Windows XP 或 Windows 11 实际启动。

同一环境的官方 i686 MinGW GCC 14.2 编译现有八个首方物理编译单元并链接 DLL 成功；
产物是 PE32 x86、OS 与子系统均 5.1，保留全部 45 项 ABI 导出。
但该版本的官方 GCC 线程运行库静态引入 `kernel32.dll!GetThreadId`，
完整三 PE 的严格 XP 闸门因此 EXIT 1；不得把该原生候选当 XP 交付包。
未改产物字节，也未放宽检查。托管两份的静态结论与这个原生失败各自独立。

使用官方 Debian Bookworm GCC 12.2 Win32 线程运行库（mingw-w64 10.0.0）
对原有相同八个原生编译单元与 DEF 复编，未改源码、链接约束、产物字节或门禁。
较旧 objdump 显示格式在当前阅读器中无法识别，改用前一候选同版本的受信 objdump
读取真实新 DLL 后，严格三 PE 出口为 0：原生仍有 45 项、系统与子系统仍是 5.1，
三份产物的 XP 后静态导入均为零。GCC14 失败证据原样保留；这仍不是 XP 实机。
