// 【模块职责】适配器档位与显存探测。
// 【上游入口与下游输出】按 Program 和 LaunchOptions 读取本机配置，通过档位设定及 Windows 接口启动客户端。
// 【线程模型与不变量】区分启动窗口与后台温控/预热线程；保持默认档位和进程退出清理。
// 【安全修改指南（供人类与轻量 AI 阅读）】修改档位、路径或温控前复测启动参数，并在 Windows 隔离目录验证。
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Windows.Forms;

namespace KritikaOfflineLauncher
{
internal static partial class P9Adapter
{
    private static int Score(string label, long vramMiB, bool battery, int ram)
    {
        string normalizedLabel = label.ToLowerInvariant().Replace("(r)", "").Replace("(tm)", "");
        bool arcCard = Regex.IsMatch(normalizedLabel, @"arc\s+[ab]\d{3}");
        bool integrated = !arcCard && (normalizedLabel.Contains("intel") ||
                                       Regex.IsMatch(normalizedLabel, @"vega\s+(\d+)|radeon\s+\d{3}m\b") ||
                                       normalizedLabel.Contains("radeon graphics"));
        if (ram <= 4096 || (!integrated && vramMiB > 0 && vramMiB < 900) ||
            Regex.IsMatch(normalizedLabel,
                          @"gt (630|640|710|730|740)\b|radeon (hd (6670|6770|6850)|r[57] 240)\b|hd " +
                              @"graphics (4000|4400|4600|500|510|5500)\b|uhd graphics 600\b"))
        {
            return 0;
        }

        if (integrated || battery)
        {
            return !battery && Regex.IsMatch(normalizedLabel, @"iris xe|arc |radeon (680m|760m|780m|880m|890m)")
                       ? 3
                       : 2;
        }

        if (vramMiB > 0 && vramMiB < 1800 ||
            Regex.IsMatch(
                normalizedLabel,
                @"gtx (650|660|670|680|750(?! ti)|850m|860m)\b|gt (650m|1030)\b|hd 7\d{3}|260x|mx150"))
        {
            return 1;
        }

        if (vramMiB > 0 && vramMiB < 3000 ||
            Regex.IsMatch(normalizedLabel, @"gtx (750 ti|760|9\d\d|1050)|mx\d+|rx (4\d\d|5[567]0)\b|arc a3"))
        {
            return 4;
        }

        if (Regex.IsMatch(normalizedLabel, @"rtx (40[789]0|50[789]0|5060 ti)|rx (7900|9070)"))
        {
            return 7;
        }

        if (Regex.IsMatch(normalizedLabel, @"rtx (30[6789]0|40\d\d|50\d\d)|rx (6[789]|7[78])|arc (a7|b5)"))
        {
            return 6;
        }

        if (normalizedLabel.Contains("nvidia") || normalizedLabel.Contains("geforce") ||
            normalizedLabel.Contains("radeon") || arcCard)
        {
            return 5;
        }

        return -1;
    }
    internal static string SelectTier(string model, long vramMiB, bool battery, int memory)
    {
        int tier = Score(model, vramMiB, battery, memory);
        return tier < 0 ? LaunchOptions.Existing : LaunchOptions.Names[11 + tier];
    }
    public static string Choose(bool battery, IEnumerable<string> adapters)
    {
        int band = -1, ram = MemoryMiB();
        foreach (string name in adapters)
        {
            band = Math.Max(band, Score(name, 0, battery, ram));
        }

        return band < 0 ? LaunchOptions.Existing : LaunchOptions.Names[11 + band];
    }
    private static long Dedicated(string label, uint raw)
    {
        // HardwareInformation.qwMemorySize, where supplied, handles adapters with > 4 GiB correctly.
        try
        {
            using (var root = Microsoft.Win32.Registry.LocalMachine.OpenSubKey(
                       @"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"))
            {
                long? dedicated = ReadDedicatedRegistryMiB(root, label);
                if (dedicated.HasValue)
                {
                    return dedicated.Value;
                }
            }
        }
        catch (System.Security.SecurityException)
        {
            FallbackJournal.Observe(FallbackKind.Environment);
        }
        catch (UnauthorizedAccessException)
        {
            FallbackJournal.Observe(FallbackKind.Environment);
        }
        catch (IOException)
        {
            FallbackJournal.Observe(FallbackKind.Environment);
        }
        return raw >= 0xfff00000U ? 4096 : raw / 1048576L;
    }
    private static long? ReadDedicatedRegistryMiB(Microsoft.Win32.RegistryKey root, string label)
    {
        if (root == null)
        {
            return null;
        }
        foreach (string slot in root.GetSubKeyNames())
        {
            if (!Regex.IsMatch(slot, @"^\d{4}$"))
            {
                continue;
            }
            using (var entry = root.OpenSubKey(slot))
            {
                long? dedicated = ReadMatchingDedicatedSlot(entry, label);
                if (dedicated.HasValue)
                {
                    return dedicated;
                }
            }
        }
        return null;
    }

    private static long? ReadMatchingDedicatedSlot(Microsoft.Win32.RegistryKey entry, string label)
    {
        if (entry == null || !String.Equals(label, entry.GetValue("DriverDesc") as string,
                                            StringComparison.OrdinalIgnoreCase))
        {
            return null;
        }
        object memoryValue = entry.GetValue("HardwareInformation.qwMemorySize");
        if (memoryValue is long && (long)memoryValue > 0)
        {
            return (long)memoryValue / 1048576;
        }
        return null;
    }

    public static string Probe()
    {
        bool battery = SystemInformation.PowerStatus.PowerLineStatus == PowerLineStatus.Offline;
        int best = -1;
        int ram = MemoryMiB();
        try
        {
            ScoreVideoControllers(battery, ram, ref best);
        }
        catch (Exception error)
        {
            if (!IsUnavailableWmi(error))
            {
                throw;
            }
            FallbackJournal.Observe(FallbackKind.Capability);
        }
        if (best >= 0)
        {
            return LaunchOptions.Names[11 + best];
        }

        var adapters = new List<string>();
        for (uint adapterIndex = 0; adapterIndex < 32; adapterIndex++)
        {
            DisplayDevice item = new DisplayDevice();
            item.cb = Marshal.SizeOf(typeof(DisplayDevice));
            if (!EnumDisplayDevices(null, adapterIndex, ref item, 0))
            {
                break;
            }

            if (!String.IsNullOrEmpty(item.Description))
            {
                adapters.Add(item.Description);
            }
        }
        return Choose(battery, adapters);
    }
    internal static bool IsUnavailableWmi(Exception error)
    {
        return error is System.Management.ManagementException || error is COMException ||
               error is UnauthorizedAccessException || error is System.Security.SecurityException;
    }

    internal static uint ControllerBytes(object raw)
    {
        if (raw is uint)
        {
            return (uint)raw;
        }
        uint bytes;
        return UInt32.TryParse(Convert.ToString(raw, CultureInfo.InvariantCulture),
                              NumberStyles.Integer, CultureInfo.InvariantCulture, out bytes)
            ? bytes : 0U;
    }

    private static void ScoreVideoControllers(bool battery, int ram, ref int best)
    {
        using (var searcher = new System.Management.ManagementObjectSearcher(
                   "SELECT Name,AdapterRAM FROM Win32_VideoController"))
        {
            using (var result = searcher.Get())
            {
                foreach (System.Management.ManagementObject item in result)
                {
                    using (item)
                    {
                        string label = Convert.ToString(item["Name"], CultureInfo.InvariantCulture);
                        if (String.IsNullOrWhiteSpace(label))
                        {
                            continue;
                        }
                        uint bytes = ControllerBytes(item["AdapterRAM"]);
                        best = Math.Max(best, Score(label, Dedicated(label, bytes), battery, ram));
                    }
                }
            }
        }
    }

    public static bool Eco(string profile)
    {
        return profile.StartsWith("ultrabook-", StringComparison.Ordinal) ||
               profile.StartsWith("potato-", StringComparison.Ordinal) ||
               profile.StartsWith("legacy-", StringComparison.Ordinal) ||
               profile.StartsWith("handheld-", StringComparison.Ordinal);
    }
}
}
