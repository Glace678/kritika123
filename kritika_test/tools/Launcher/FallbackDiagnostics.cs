// 【模块职责】当前进程回退计数。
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
// 只在发生回退时计次。单独呈现配置恢复问题，不能把未恢复误报为已处理。
// 线程与界面均只记录固定类别；不传递路径、异常正文、主机名或账号信息。
internal enum FallbackKind
{
    Environment,
    Display,
    Replace,
    Recovery,
    Scheduling,
    Clock,
    Warmup,
    FileRead,
    Configuration,
    Capability,
    Output,
    Closing,
    ProcessView,
    Connection,
    Count
}

internal static class FallbackJournal
{
    private static readonly long[] Counts = new long[(int)FallbackKind.Count];

    internal static void Observe(FallbackKind kind)
    {
        int index = (int)kind;
        if (index < 0 || index >= Counts.Length)
        {
            throw new ArgumentOutOfRangeException("kind");
        }
        Interlocked.Increment(ref Counts[index]);
    }

    private static void Append(StringBuilder target, FallbackKind kind, string label)
    {
        long count = Interlocked.Read(ref Counts[(int)kind]);
        if (count > 0)
        {
            target.Append("\r\n").Append(label).Append("：").Append(count.ToString(CultureInfo.InvariantCulture));
        }
    }

    internal static string ActiveRows()
    {
        var target = new StringBuilder();
        Append(target, FallbackKind.Environment, "系统及硬件信息");
        Append(target, FallbackKind.Display, "界面控制");
        Append(target, FallbackKind.Replace, "配置写入回退");
        Append(target, FallbackKind.Recovery, "备份保留或未能恢复");
        Append(target, FallbackKind.Scheduling, "调度及前后台切换");
        Append(target, FallbackKind.Clock, "定时器申请或释放");
        Append(target, FallbackKind.Warmup, "预热目录或队列");
        Append(target, FallbackKind.FileRead, "预热文件读取");
        Append(target, FallbackKind.Configuration, "本地端口读取或主机选项保存");
        Append(target, FallbackKind.Capability, "可选能力检测");
        Append(target, FallbackKind.Output, "输出或内存监测");
        Append(target, FallbackKind.Closing, "会话关闭与资源释放");
        Append(target, FallbackKind.ProcessView, "活动窗口查询");
        Append(target, FallbackKind.Connection, "服务端连接暂不可用");
        return target.ToString();
    }
}

// 【模块职责】统计可选本机界面与诊断回退，不收集路径、内容或异常。
// 【上游入口与下游输出】固定异常分支累加；仅经用户主动打开的托盘诊断显示。
// 【线程模型与不变量】原子长整型，正常路径无额外 I/O。
// 【安全修改指南】禁止从此处调用日志、文件系统、网络或底层诊断。
internal static class LocalFallbackDiagnostics
{
    private static long iconLoadCount;
    internal static void iconLoad()
    {
        Interlocked.Increment(ref iconLoadCount);
    }

    private static long imageLoadCount;
    internal static void imageLoad()
    {
        Interlocked.Increment(ref imageLoadCount);
    }

    private static long trayCreateCount;
    internal static void trayCreate()
    {
        Interlocked.Increment(ref trayCreateCount);
    }

    private static long openLogFolderCount;
    internal static void openLogFolder()
    {
        Interlocked.Increment(ref openLogFolderCount);
    }

    private static long crashHintIoCount;
    internal static void crashHintIo()
    {
        Interlocked.Increment(ref crashHintIoCount);
    }

    private static long crashHintPermissionCount;
    internal static void crashHintPermission()
    {
        Interlocked.Increment(ref crashHintPermissionCount);
    }

    private static long dpiReadCount;
    internal static void dpiRead()
    {
        Interlocked.Increment(ref dpiReadCount);
    }

    private static long displayListCount;
    internal static void displayList()
    {
        Interlocked.Increment(ref displayListCount);
    }

    private static long displayCheckCount;
    internal static void displayCheck()
    {
        Interlocked.Increment(ref displayCheckCount);
    }

    private static string Count(ref long counter)
    {
        return Interlocked.Read(ref counter).ToString(CultureInfo.InvariantCulture);
    }

    internal static string Summary()
    {
        return "图标载入：" + Count(ref iconLoadCount) + "\r\n" +
            "启动画片载入：" + Count(ref imageLoadCount) + "\r\n" +
            "托盘创建：" + Count(ref trayCreateCount) + "\r\n" +
            "诊断目录打开：" + Count(ref openLogFolderCount) + "\r\n" +
            "本地崩溃提示写入：" + Count(ref crashHintIoCount) + "\r\n" +
            "本地崩溃提示权限：" + Count(ref crashHintPermissionCount) + "\r\n" +
            "窗口 DPI 取值：" + Count(ref dpiReadCount) + "\r\n" +
            "显示模式枚举：" + Count(ref displayListCount) + "\r\n" +
            "显示模式核对：" + Count(ref displayCheckCount) + FallbackJournal.ActiveRows();
    }
}
}
