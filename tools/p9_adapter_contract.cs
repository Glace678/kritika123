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
    private static int Main()
    {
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
