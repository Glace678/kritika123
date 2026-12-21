// 【模块职责】处理器拓扑、亲和掩码与预热。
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
internal static partial class P9Adapter
{
    internal static void QueryCpuTopology(out int physicalCores, out int logicalProcessors)
    {
        logicalProcessors = Math.Max(1, Environment.ProcessorCount);
        physicalCores = logicalProcessors;
        try
        {
            int cores = ReadPhysicalProcessorCount();
            if (cores >= 1 && cores <= logicalProcessors)
            {
                physicalCores = cores;
            }
        }
        catch
        {
            FallbackJournal.Observe(FallbackKind.Environment);
        }
    }
    private static int ReadPhysicalProcessorCount()
    {
        int cores = 0;
        using (var searcher = new System.Management.ManagementObjectSearcher(
                   "SELECT NumberOfCores FROM Win32_Processor"))
        {
            using (var res = searcher.Get())
            {
                foreach (System.Management.ManagementObject item in res)
                {
                    using (item)
                    {
                        cores += Convert.ToInt32(item["NumberOfCores"], CultureInfo.InvariantCulture);
                    }
                }
            }
        }

        return cores;
    }

    internal static void ComputeAffinityMasks(int physicalCores, int logicalProcessors, out int gameMask,
                                              out int serverMask)
    {
        gameMask = 0;
        serverMask = 0;
        // x86 IntPtr is 32-bit signed: restrict bit indices strictly to [0..30].
        int lp = Math.Min(logicalProcessors, 30);
        if (lp < 6)
        {
            return;
        }

        bool hasSmt = logicalProcessors > physicalCores;
        bool isHybrid = hasSmt && logicalProcessors < physicalCores * 2;
        if (isHybrid)
        {
            // Intel hybrid topology: P-cores occupy logical CPUs [0 .. 2*pCores-1] with SMT pairs (2i,
            // 2i+1); E-cores follow.
            int pCores = Math.Max(1, logicalProcessors - physicalCores);
            if (pCores <= 2)
            {
                // 2P+8E ultrabooks (e.g. i5-1235U/1335U): keep JFZR on all 4 P-core threads, zero E-core
                // bounce.
                for (int bit = 0; bit < Math.Min(pCores * 2, lp); bit++)
                {
                    gameMask |= (1 << bit);
                }
            }
            else
            {
                int use = Math.Min(6, pCores);
                for (int logicalIndex = 0; logicalIndex < use && (logicalIndex * 2) < lp; logicalIndex++)
                {
                    gameMask |= (1 << (logicalIndex * 2));
                }
            }
        }
        else if (hasSmt)
        {
            // Symmetric SMT (e.g. 4C/8T, 6C/12T, 8C/16T): pick 4-6 distinct even physical cores, leaving
            // tail cores for OS + local server.
            int use = physicalCores >= 8 ? 6 : 4;
            for (int logicalIndex = 0; logicalIndex < use && (logicalIndex * 2) < lp; logicalIndex++)
            {
                gameMask |= (1 << (logicalIndex * 2));
            }
        }
        else if (lp >= 8)
        {
            int use = Math.Min(6, lp - 2);
            for (int logicalIndex = 0; logicalIndex < use; logicalIndex++)
            {
                gameMask |= (1 << logicalIndex);
            }
        }
        if (lp >= 8)
        {
            // Pin local Java server to the last 2 logical CPUs (E-cores on hybrid, tail CCD cores on
            // symmetric) so it never preempts DX9 render thread.
            int candidate = (1 << (lp - 1)) | (1 << (lp - 2));
            if ((candidate & gameMask) == 0)
            {
                serverMask = candidate;
            }
        }
    }
    internal static int Warmup(int requested)
    {
        int memory = MemoryMiB();
        int allowed;
        if (memory < 6144)
        {
            allowed = 64;
        }
        else
        {
            if (memory < 10000)
            {
                allowed = 256;
            }
            else
            {
                if (memory < 16000)
                {
                    allowed = 512;
                }
                else
                {
                    allowed = 1024;
                }
            }
        };
        return Math.Min(requested, allowed);
    }
}
}
