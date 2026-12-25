// 【模块职责】系统文件替换与后台电源策略。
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
internal static partial class NativeMethods
{

    public static void SafeReplaceFile(string tempPath, string targetPath)
    {
        if (!File.Exists(targetPath))
        {
            File.Move(tempPath, targetPath);
            return;
        }
        try
        {
            File.Replace(tempPath, targetPath, null);
            return;
        }
        catch (PlatformNotSupportedException)
        {
            FallbackJournal.Observe(FallbackKind.Replace);
        }
        catch (IOException error)
        {
            // FAT or an older provider may not implement ReplaceFile. A locked, missing or
            // unwritable file is not that case: never move the good settings aside for it.
            int win32 = error.HResult & 0xffff;
            if (win32 != 1 && win32 != 50 && win32 != 120)
            {
                throw;
            }
            FallbackJournal.Observe(FallbackKind.Replace);
        }
        ReplaceWithBackup(tempPath, targetPath);
    }

    private static void ReplaceWithBackup(string tempPath, string targetPath)
    {
        string backup = targetPath + ".bak-" + Guid.NewGuid().ToString("N");
        File.Move(targetPath, backup);
        try
        {
            File.Move(tempPath, targetPath);
        }
        catch (Exception replacementFailed)
        {
            RestoreIfTargetAbsent(backup, targetPath, replacementFailed);
            throw;
        }
        try
        {
            File.Delete(backup);
        }
        catch (IOException)
        {
            FallbackJournal.Observe(FallbackKind.Recovery);
        }
        catch (UnauthorizedAccessException)
        {
            FallbackJournal.Observe(FallbackKind.Recovery);
        }
    }

    private static void RestoreIfTargetAbsent(string backup, string targetPath, Exception replacementFailed)
    {
        if (File.Exists(targetPath))
        {
            // Another writer won the target. Retain both its file and the original backup.
            FallbackJournal.Observe(FallbackKind.Recovery);
            return;
        }
        try
        {
            File.Move(backup, targetPath);
        }
        catch (IOException restoreFailed)
        {
            FallbackJournal.Observe(FallbackKind.Recovery);
            throw new IOException("Settings replacement and restore both failed; the backup was retained.",
                                  new AggregateException(replacementFailed, restoreFailed));
        }
        catch (UnauthorizedAccessException restoreFailed)
        {
            FallbackJournal.Observe(FallbackKind.Recovery);
            throw new IOException("Settings replacement and restore both failed; the backup was retained.",
                                  new AggregateException(replacementFailed, restoreFailed));
        }
    }

    public static bool TrySetMemoryPriority(IntPtr processHandle, uint priority)
    {
        if (processHandle == IntPtr.Zero || !IsWin8OrLater())
        {
            return false;
        }

        try
        {
            MEMORY_PRIORITY_INFORMATION info = new MEMORY_PRIORITY_INFORMATION();
            info.MemoryPriority = priority;
            return SetProcessInformation(processHandle, ProcessMemoryPriority, ref info,
                                         (uint)Marshal.SizeOf(typeof(MEMORY_PRIORITY_INFORMATION)));
        }
        catch (EntryPointNotFoundException)
        {
            return false;
        }
        catch (DllNotFoundException)
        {
            return false;
        }
    }

    public static bool EnsureWin11FlipPreference(string exePath, bool preferPowerSavingGpu)
    {
        if (!SupportsWin10FlipUpgrade())
        {
            return false;
        }

        try
        {
            string full = Path.GetFullPath(exePath);
            using (var key = Microsoft.Win32.Registry.CurrentUser.CreateSubKey(
                       @"Software\Microsoft\DirectX\UserGpuPreferences"))
            {
                if (key == null)
                {
                    return false;
                }

                string current = key.GetValue(full) as string;
                string next = current == null ? "" : current.Trim();
                bool hasSwap =
                    next.IndexOf("SwapEffectUpgradeEnable=", StringComparison.OrdinalIgnoreCase) >= 0;
                bool hasGpu = next.IndexOf("GpuPreference=", StringComparison.OrdinalIgnoreCase) >= 0;
                if (next.Length > 0 && !next.EndsWith(";", StringComparison.Ordinal))
                {
                    next += ";";
                }

                if (!hasGpu)
                {
                    next += preferPowerSavingGpu ? "GpuPreference=1;" : "GpuPreference=2;";
                }

                if (!hasSwap)
                {
                    next += "SwapEffectUpgradeEnable=1;";
                }

                if (!string.Equals(next, current, StringComparison.Ordinal))
                {
                    key.SetValue(full, next, Microsoft.Win32.RegistryValueKind.String);
                }

                return true;
            }
        }
        catch (IOException)
        {
            FallbackJournal.Observe(FallbackKind.Capability);
            return false;
        }
        catch (UnauthorizedAccessException)
        {
            FallbackJournal.Observe(FallbackKind.Capability);
            return false;
        }
        catch (System.Security.SecurityException)
        {
            FallbackJournal.Observe(FallbackKind.Capability);
            return false;
        }
    }

    public static string ReadWin11FlipPreference(string exePath)
    {
        if (!SupportsWin10FlipUpgrade())
        {
            return "not_applicable_legacy_os";
        }

        try
        {
            string full = Path.GetFullPath(exePath);
            using (var key = Microsoft.Win32.Registry.CurrentUser.OpenSubKey(
                       @"Software\Microsoft\DirectX\UserGpuPreferences"))
            {
                if (key == null)
                {
                    return "unset";
                }

                string val = key.GetValue(full) as string;
                return string.IsNullOrEmpty(val) ? "unset" : val;
            }
        }
        catch
        {
            return "unavailable";
        }
    }

    public static bool TrySetPowerThrottling(IntPtr processHandle, bool enableEcoQos)
    {
        if (processHandle == IntPtr.Zero || !IsWin8OrLater())
        {
            return false;
        }

        uint size = (uint)Marshal.SizeOf(typeof(PROCESS_POWER_THROTTLING_STATE));
        try
        {
            PROCESS_POWER_THROTTLING_STATE state = new PROCESS_POWER_THROTTLING_STATE();
            state.Version = PROCESS_POWER_THROTTLING_CURRENT_VERSION;
            state.ControlMask =
                PROCESS_POWER_THROTTLING_EXECUTION_SPEED | PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION;
            state.StateMask = enableEcoQos ? (PROCESS_POWER_THROTTLING_EXECUTION_SPEED |
                                              PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION)
                                           : 0U;
            if (SetProcessInformation(processHandle, ProcessPowerThrottling, ref state, size))
            {
                return true;
            }

            // Windows 10 pre-21H2 only supports EXECUTION_SPEED without IGNORE_TIMER_RESOLUTION.
            state.ControlMask = PROCESS_POWER_THROTTLING_EXECUTION_SPEED;
            state.StateMask = enableEcoQos ? PROCESS_POWER_THROTTLING_EXECUTION_SPEED : 0U;
            return SetProcessInformation(processHandle, ProcessPowerThrottling, ref state, size);
        }
        catch (EntryPointNotFoundException)
        {
            return false;
        }
        catch (DllNotFoundException)
        {
            return false;
        }
    }
}
}
