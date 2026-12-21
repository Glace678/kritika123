// 【模块职责】创建启动会话、显示启动窗并启动预热。
// 【上游入口与下游输出】按 Program 和 LaunchOptions 读取本机配置，通过档位设定及 Windows 接口启动客户端。
// 【线程模型与不变量】区分启动窗口与后台温控/预热线程；保持默认档位和进程退出清理。
// 【安全修改指南（供人类与轻量 AI 阅读）】修改档位、路径或温控前复测启动参数，并在 Windows 隔离目录验证。
using System;
using System.Diagnostics;
using System.Collections.Generic;
using System.Globalization;
using System.Security.Cryptography;
using System.Drawing;
using System.IO;
using System.Net.Sockets;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;
using System.Xml;

namespace KritikaOfflineLauncher
{
internal static partial class Program
{

    private static int Launch(string baseDir, LaunchOptions flags, LaunchTrace trace)
    {
        trace.Mark("launcher_start");
        ProfileSettings profile = ProfileSettings.Read(baseDir, flags);
        trace.Mark("adapter_profile_index", Array.IndexOf(LaunchOptions.Names, flags.Profile));
        trace.Mark("sequential_warmup_mib", profile.WarmupMiB);
        int activeHz = P9Adapter.ActiveDisplayHz();
        bool onBattery = SystemInformation.PowerStatus.PowerLineStatus == PowerLineStatus.Offline;
        int ? targetFps, physxHz;
        P9Adapter.ResolveFrameTarget(flags.Profile, activeHz, onBattery, flags.Fps, flags.MatchMonitorHz,
                                     out targetFps, out physxHz);
        if (flags.RepairOnly)
        {
            using (Process active = FindRunningGame(Path.Combine(baseDir, "JFZR.exe")))
            {
                if (active != null)
                {
                    throw new IOException("请先关闭当前本地客户端。");
                }
            }

            EnsureSafeOptionXml(Path.Combine(baseDir, "option.xml"), profile, flags, targetFps);
            return 0;
        }
        string gameExe = Path.Combine(baseDir, "JFZR.exe");
        if (LaunchOptions.IsP6Profile(flags.Profile) && !CheckPhysicsFiles(baseDir, trace))
        {
            ShowError("P6：未找到完整的本地 PhysX 依赖，请恢复原版文件，或使用原设置。");
            return 7;
        }
        var session = new LaunchSession(baseDir, flags, trace, profile, gameExe, activeHz,
                                        onBattery, targetFps, physxHz);
        int validation = session.ValidateBeforeLaunch();
        if (validation >= 0)
        {
            return validation;
        }

        bool createdNew;
        using (Mutex mutex = new Mutex(true, "Local\\KritikaOfflineLauncher_SingleInstance", out createdNew))
        {
            if (!createdNew)
            {
                return 0;
            }
            return session.Run();
        }
    }
}
}
