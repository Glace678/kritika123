// 【模块职责】温度读取与降载。
// 【上游入口与下游输出】按 Program 和 LaunchOptions 读取本机配置，通过档位设定及 Windows 接口启动客户端。
// 【线程模型与不变量】区分启动窗口与后台温控/预热线程；保持默认档位和进程退出清理。
// 【安全修改指南（供人类与轻量 AI 阅读）】修改档位、路径或温控前复测启动参数，并在 Windows 隔离目录验证。
using System;
using System.Globalization;
using System.IO;
using System.Text;
using System.Threading;

namespace KritikaOfflineLauncher
{
// ACPI reports a thermal zone, not necessarily the GPU. Missing sensors never become fake zero readings.
internal sealed class ThermalMonitor
{
    private readonly object stopSignal = new object();
    private bool stopped;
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
        int delay = 0;
        while (WaitForNext(delay))
        {
            double hottest;
            try
            {
                hottest = ReadHottestAcpiZone();
            }
            catch (Exception error)
            {
                if (!P9Adapter.IsUnavailableWmi(error))
                {
                    throw;
                }
                FallbackJournal.Observe(FallbackKind.Capability);
                hottest = Double.NaN;
            }
            delay = ObserveHottest(hottest);
        }
    }

    internal int ObserveHottest(double hottest)
    {
        if (Double.IsNaN(hottest) || hottest < 0 || hottest > 125)
        {
            return 300000; // An absent WMI sensor is optional; don't poll it every few seconds.
        }
        Interlocked.Exchange(ref level, Step(Level, hottest));
        return 7500;
    }

    internal bool WaitForNext(int milliseconds)
    {
        lock (stopSignal)
        {
            if (!stopped && milliseconds > 0)
            {
                Monitor.Wait(stopSignal, milliseconds);
            }
            return !stopped;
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
                        hottest = MaxValidTemperature(hottest, thermalZone["CurrentTemperature"]);
                    }
                }
            }
        }

        return hottest;
    }

    internal static double MaxValidTemperature(double hottest, object raw)
    {
        double tenthsKelvin;
        if (!Double.TryParse(Convert.ToString(raw, CultureInfo.InvariantCulture), NumberStyles.Float,
                             CultureInfo.InvariantCulture, out tenthsKelvin))
        {
            return hottest;
        }
        double celsius = tenthsKelvin / 10.0 - 273.15;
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
        lock (stopSignal)
        {
            stopped = true;
            Monitor.PulseAll(stopSignal);
        }
    }
    public static int FrameReport(string path, string destination)
    {
        // Read one frame duration in milliseconds per line, from an owner's display instrumentation.
        if (new FileInfo(path).Length > 33554432L || File.Exists(destination))
        {
            return 9;
        }

        var samples = new FrameTimeTail();
        foreach (string row in File.ReadLines(path))
        {
            double ms;
            if (!Double.TryParse(row, NumberStyles.Float, CultureInfo.InvariantCulture, out ms) ||
                !(ms >= 0.001 && ms < 60000) || samples.Count >= FrameTimeTail.MaxFrames)
            {
                return 9;
            }

            samples.Add(ms);
        }
        if (samples.Count < 1000)
        {
            return 9;
        }

        samples.SortRetained();
        double low = samples.SlowFraction(.01);
        double veryLow = samples.SlowFraction(.001);
        using (var stream = new FileStream(destination, FileMode.CreateNew, FileAccess.Write, FileShare.None))
        {
            using (var writer = new StreamWriter(stream, new UTF8Encoding(false)))
            {
                writer.WriteLine("{" +
                                 String.Format(CultureInfo.InvariantCulture,
                                               "\"frames\":{0},\"low_1pct\":{1:F3},\"low_0_1pct\":{2:F3}",
                                               samples.Count, low, veryLow) +
                                 "}");
            }
        }

        return 0;
    }
}

// Only the worst 1% can contribute to either exported statistic. Before the
// final record count is known, retain the worst 10,000 of at most one million.
internal sealed class FrameTimeTail
{
    internal const int MaxFrames = 1000000;
    private const int Limit = MaxFrames / 100;
    private double[] worst = new double[1024];
    private int retained;
    internal int Count
    {
        get;
        private set;
    }
    internal int Retained
    {
        get { return retained; }
    }

    internal void Add(double duration)
    {
        Count++;
        if (retained < Limit)
        {
            if (retained == worst.Length)
            {
                Array.Resize(ref worst, Math.Min(Limit, retained * 2));
            }
            worst[retained++] = duration;
            if (retained == Limit)
            {
                for (int parent = retained / 2 - 1; parent >= 0; parent--)
                {
                    SiftDown(parent);
                }
            }
            return;
        }
        if (duration > worst[0])
        {
            worst[0] = duration;
            SiftDown(0);
        }
    }

    private void SiftDown(int root)
    {
        double entry = worst[root];
        for (int child = root * 2 + 1; child < retained; child = root * 2 + 1)
        {
            if (child + 1 < retained && worst[child + 1] < worst[child])
            {
                child++;
            }
            if (entry <= worst[child])
            {
                break;
            }
            worst[root] = worst[child];
            root = child;
        }
        worst[root] = entry;
    }

    internal void SortRetained()
    {
        Array.Sort(worst, 0, retained);
    }

    internal double SlowFraction(double fraction)
    {
        int tailCount = (int)Math.Ceiling(fraction * Count);
        double sum = 0;
        for (int offset = 0; offset < tailCount; offset++)
        {
            sum += worst[retained - 1 - offset];
        }
        return 1000 * tailCount / sum;
    }
}
}
