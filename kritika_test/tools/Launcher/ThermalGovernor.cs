// 【模块职责】温度读取与降载。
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
// ACPI reports a thermal zone, not necessarily the GPU. Missing sensors never become fake zero readings.
internal sealed class ThermalMonitor
{
    private volatile bool stopped;
    private int level;
    internal int Level
    {
        get {
            return Thread.VolatileRead(ref level);
        }
    }
    internal static int Step(int old, double celsius)
    {
        if (Double.IsNaN(celsius) || celsius < 0 || celsius > 125)
        {
            return old;
        }

        if (celsius >= 88)
        {
            return 2;
        }

        if (old == 2 && celsius >= 80)
        {
            return 2;
        }

        if (celsius >= 74)
        {
            return 1;
        }

        if (old >= 1 && celsius >= 66)
        {
            return 1;
        }

        return 0;
    }
    private void Poll()
    {
        while (!stopped)
        {
            try
            {
                double hottest = ReadHottestAcpiZone();
                if (Double.IsNaN(hottest))
                {
                    return;
                }

                Interlocked.Exchange(ref level, Step(Level, hottest));
            }
            catch (Exception)
            {
                // WMI is optional. Keep the last measured level; never treat a failed poll as cold.
                FallbackJournal.Observe(FallbackKind.Capability);
                return;
            }
            Thread.Sleep(7500);
        }
    }

    private static double ReadHottestAcpiZone()
    {
        double hottest = Double.NaN;
        using (var searcher = new System.Management.ManagementObjectSearcher(
                   @"root\WMI", "SELECT CurrentTemperature FROM MSAcpi_ThermalZoneTemperature"))
        {
            using (var values = searcher.Get())
            {
                foreach (System.Management.ManagementObject thermalZone in values)
                {
                    using (thermalZone)
                    {
                        hottest = MaxValidTemperature(hottest, thermalZone);
                    }
                }
            }
        }

        return hottest;
    }

    private static double MaxValidTemperature(double hottest, System.Management.ManagementObject thermalZone)
    {
        double celsius = Convert.ToDouble(thermalZone["CurrentTemperature"], CultureInfo.InvariantCulture)
            / 10.0 - 273.15;
        if (celsius >= 0 && celsius <= 125 && (Double.IsNaN(hottest) || celsius > hottest))
        {
            return celsius;
        }
        return hottest;
    }

    public void Start()
    {
        new Thread(Poll) { IsBackground = true, Priority = ThreadPriority.Lowest }.Start();
    }
    public void Stop()
    {
        stopped = true;
    }
    public static int FrameReport(string path, string destination)
    {
        // Read one frame duration in milliseconds per line, from an owner's display instrumentation.
        if (new FileInfo(path).Length > 33554432L || File.Exists(destination))
        {
            return 9;
        }

        var samples = new List<double>();
        foreach (string row in File.ReadLines(path))
        {
            double ms;
            if (!Double.TryParse(row, NumberStyles.Float, CultureInfo.InvariantCulture, out ms) ||
                !(ms >= 0.001 && ms < 60000) || samples.Count >= 1000000)
            {
                return 9;
            }

            samples.Add(ms);
        }
        if (samples.Count < 1000)
        {
            return 9;
        }

        samples.Sort();
        samples.Reverse();
        using (var stream = new FileStream(destination, FileMode.CreateNew, FileAccess.Write, FileShare.None))
        {
            using (var writer = new StreamWriter(stream, new UTF8Encoding(false)))
            {
                writer.WriteLine("{" +
                                 String.Format(CultureInfo.InvariantCulture,
                                               "\"frames\":{0},\"low_1pct\":{1:F3},\"low_0_1pct\":{2:F3}",
                                               samples.Count, Slow(samples, .01), Slow(samples, .001)) +
                                 "}");
            }
        }

        return 0;
    }
    private static double Slow(List<double> times, double fraction)
    {
        int tailCount = (int)Math.Ceiling(fraction * times.Count);
        double sum = 0;
        for (int tailIndex = 0; tailIndex < tailCount; tailIndex++)
        {
            sum += times[tailIndex];
        }
        return 1000 * tailCount / sum;
    }
}
}
