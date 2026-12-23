// Separate test entry. Compile alongside the real launcher using
// /main:KritikaOfflineLauncher.AdapterContract.
using System;
using System.Globalization;
using System.IO;
namespace KritikaOfflineLauncher
{
internal static class AdapterContract
{
    private static void Check(bool value, string name)
    {
        if (!value)
        {
            throw new InvalidDataException(name);
        }
    }
    private static void CheckMalformedAndTransientSensors()
    {
        Check(P9Adapter.ControllerBytes(null) == 0 && P9Adapter.ControllerBytes("bad") == 0 &&
              P9Adapter.ControllerBytes(-1) == 0 && P9Adapter.ControllerBytes("4294967296") == 0,
              "invalid VRAM does not discard the remaining GPU records");
        Check(P9Adapter.ControllerBytes(UInt32.MaxValue) == UInt32.MaxValue &&
              P9Adapter.ControllerBytes("2147483648") == 2147483648U, "unsigned VRAM");
        Check(!P9Adapter.IsUnavailableWmi(new InvalidOperationException()) &&
              P9Adapter.IsUnavailableWmi(new UnauthorizedAccessException()), "only optional sensor failures");
        double hottest = Double.NaN;
        object[] rows = { null, "bad", "NaN", UInt32.MaxValue, 3500U, -4, "3600", 3300 };
        foreach (object row in rows)
        {
            hottest = ThermalMonitor.MaxValidTemperature(hottest, row);
        }
        Check(Math.Abs(hottest - 86.85) < .00001, "later valid zone survives malformed neighbors");
        var monitor = new ThermalMonitor();
        Check(monitor.ObserveHottest(91) == 7500 && monitor.Level == 2, "hot observation");
        Check(monitor.ObserveHottest(Double.NaN) == 300000 && monitor.Level == 2, "loss is not cold");
        Check(monitor.ObserveHottest(59) == 7500 && monitor.Level == 0, "sensor resumed");
        var entered = new System.Threading.ManualResetEvent(false);
        bool result = true;
        var thread = new System.Threading.Thread(delegate() { entered.Set(); result = monitor.WaitForNext(300000); });
        thread.Start();
        Check(entered.WaitOne(3000), "wait thread started");
        monitor.Stop();
        Check(thread.Join(3000) && !result && !monitor.WaitForNext(0), "stop wakes slow retry");
        entered.Close();
    }

    private static int Main(string[] args)
    {
        if (args.Length == 1 && args[0] == "--native-gpu-probe")
        {
            string profile = P9Adapter.Probe();
            Check(!String.IsNullOrWhiteSpace(profile), "native Windows adapter selection");
            Console.WriteLine("WINDOWS ADAPTER PROFILE: " + profile);
            return 0;
        }
        CheckMalformedAndTransientSensors();
        int state = 0;
        double[] samples = { 60, 75,         69, 74,  88, 83,         80, 79, 67,
                             65, Double.NaN, -1, 126, 91, Double.NaN, 79, 59 };
        int[] expected = { 0, 1, 1, 1, 2, 2, 2, 1, 1, 0, 0, 0, 0, 2, 2, 1, 0 };
        for (int sampleIndex = 0; sampleIndex < samples.Length; sampleIndex++)
        {
            state = ThermalMonitor.Step(state, samples[sampleIndex]);
            Check(state == expected[sampleIndex], "ACPI hysteresis");
        }
        int total = 0, errors = 0;
        string line;
        while ((line = Console.ReadLine()) != null)
        {
            string[] columns = line.Split('\t');
            Check(columns.Length == 3, "schema");
            long memory = Int64.Parse(columns[1], CultureInfo.InvariantCulture);
            string chosen = P9Adapter.SelectTier(columns[0], memory, false, 16384);
            string battery = P9Adapter.SelectTier(columns[0], memory, true, 8192);
            string low = P9Adapter.SelectTier(columns[0], memory, false, 4096);
            Check(low == LaunchOptions.Names[11], "low memory cap");
            Check(battery == LaunchOptions.Names[11] || battery == LaunchOptions.Names[13], "battery cap");
            if (chosen != columns[2])
            {
                Console.WriteLine("MISMATCH\t" + columns[0] + "\t" + columns[2] + "\t" + chosen);
                errors++;
            }
            ++total;
        }
        Console.WriteLine("TOTAL\t" + total + "\t" + errors + "\t" + samples.Length);
        return total == 60 && errors == 0 ? 0 : 1;
    }
}
}
