// 【模块职责】屏幕尺寸及安全分辨率配置恢复。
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

    private static void GetLogicalScreenMetrics(out int logicalBoundsW, out int logicalBoundsH,
                                                out int logicalWorkW, out int logicalWorkH)
    {
        Rectangle bounds = Screen.PrimaryScreen.Bounds;
        Rectangle work = Screen.PrimaryScreen.WorkingArea;
        float dpiX = 96.0f;
        float dpiY = 96.0f;
        try
        {
            using (Graphics graphics = Graphics.FromHwnd(IntPtr.Zero))
            {
                if (graphics.DpiX > 0.0f)
                {
                    dpiX = graphics.DpiX;
                }

                if (graphics.DpiY > 0.0f)
                {
                    dpiY = graphics.DpiY;
                }
            }
        }
        catch
        {
            LocalFallbackDiagnostics.dpiRead();
        }
        // JFZR.exe is DPI-unaware, so its windowed Resolution must be expressed in 96-DPI logical pixels
        // to avoid overflowing the monitor when Windows desktop scaling (>100%) is active.
        logicalBoundsW = Math.Max(640, (int)Math.Round(bounds.Width * 96.0 / dpiX));
        logicalBoundsH = Math.Max(480, (int)Math.Round(bounds.Height * 96.0 / dpiY));
        logicalWorkW = Math.Max(640, (int)Math.Round(work.Width * 96.0 / dpiX));
        logicalWorkH = Math.Max(480, (int)Math.Round(work.Height * 96.0 / dpiY));
    }

    private static void PickStandardSafeResolution(int logicalWorkW, int logicalWorkH, out int safeW,
                                                   out int safeH)
    {
        // Pick the largest hardware-enumerated 32-bit display mode that fits inside the logical working
        // area (e.g. 1920x1080 on a 2560x1440@125% desktop) so JFZR.exe's D3D9 screenmode validator never
        // rejects it.
        int bestW = 0;
        int bestH = 0;
        try
        {
            NativeMethods.DEVMODE dm = new NativeMethods.DEVMODE();
            dm.dmSize = (short)Marshal.SizeOf(typeof(NativeMethods.DEVMODE));
            for (int modeIdx = 0; NativeMethods.EnumDisplaySettings(null, modeIdx, ref dm); modeIdx++)
            {
                if (dm.dmBitsPerPel == 32 && dm.dmPelsWidth >= 640 && dm.dmPelsHeight >= 480 &&
                    dm.dmPelsWidth <= logicalWorkW && dm.dmPelsHeight <= logicalWorkH)
                {
                    long area = (long)dm.dmPelsWidth * (long)dm.dmPelsHeight;
                    long bestArea = (long)bestW * (long)bestH;
                    if (area > bestArea)
                    {
                        bestW = dm.dmPelsWidth;
                        bestH = dm.dmPelsHeight;
                    }
                }
            }
        }
        catch
        {
            LocalFallbackDiagnostics.displayList();
        }

        if (bestW >= 640 && bestH >= 480)
        {
            safeW = bestW;
            safeH = bestH;
            return;
        }
        // Do not fabricate a driver mode when enumeration is unavailable.
        throw new InvalidOperationException("找不到能显示在桌面内的 32 位 D3D9 分辨率。");
    }

    private static bool IsEnumeratedDisplayMode(int modeWidth, int modeHeight)
    {
        try
        {
            NativeMethods.DEVMODE dm = new NativeMethods.DEVMODE();
            dm.dmSize = (short)Marshal.SizeOf(typeof(NativeMethods.DEVMODE));
            for (int modeIdx = 0; NativeMethods.EnumDisplaySettings(null, modeIdx, ref dm); modeIdx++)
            {
                if (dm.dmBitsPerPel == 32 && dm.dmPelsWidth == modeWidth && dm.dmPelsHeight == modeHeight)
                {
                    return true;
                }
            }
        }
        catch
        {
            LocalFallbackDiagnostics.displayCheck();
        }
        return false;
    }

    private static XmlElement OptionTree(XmlDocument doc)
    {
        if (doc.DocumentElement == null || doc.DocumentElement.Name != "allm")
        {
            throw new FormatException("option.xml 根节点不正确。");
        }

        XmlElement options = ProfileSettings.Child(doc.DocumentElement, "Option", false);
        if (options == null)
        {
            throw new FormatException("option.xml 缺少唯一 Option 节点。");
        }

        return options;
    }

    private static void EnsureSafeOptionXml(string path, ProfileSettings profile, LaunchOptions flags,
                                            int? matchedFps)
    {
        int boundW, boundH, workW, workH;
        GetLogicalScreenMetrics(out boundW, out boundH, out workW, out workH);
        bool forceWrite;
        XmlDocument doc = LoadOrRecoverOptionXml(path, out forceWrite);
        XmlElement opt = OptionTree(doc);
        forceWrite |= RepairOptionResolution(opt, flags, boundW, boundH, workW, workH);
        forceWrite |= profile.ApplyOption(opt, flags, matchedFps, Path.GetDirectoryName(path));
        if (forceWrite)
        {
            WriteUtf16LeXml(path, doc);
        }
    }

    private static XmlDocument LoadOrRecoverOptionXml(string path, out bool forceWrite)
    {
        XmlDocument doc = null;
        forceWrite = false;
        if (File.Exists(path))
        {
            try
            {
                doc = ProfileSettings.ReadXml(path, 32L * 1024 * 1024);
                OptionTree(doc);
                using (FileStream stream = File.OpenRead(path))
                {
                    forceWrite = stream.ReadByte() != 0xFF || stream.ReadByte() != 0xFE;
                }
            }
            catch (XmlException)
            {
                doc = null;
            }
            catch (FormatException)
            {
                doc = null;
            }
            if (doc == null)
            {
                string backup = Path.Combine(Path.GetDirectoryName(path), "option.sm1.bak");
                if (!File.Exists(backup))
                {
                    throw new IOException("原 option.xml 损坏，没有可解析备份；原文件未改。");
                }

                doc = ProfileSettings.ReadXml(backup, 32L * 1024 * 1024);
                OptionTree(doc);
                string saved = path + ".invalid-" + Guid.NewGuid().ToString("N") + ".bak";
                File.Copy(path, saved, false);
                forceWrite = true;
            }
        }
        else
        {
            doc = new XmlDocument();
            doc.XmlResolver = null;
            doc.LoadXml("<allm version=\"(0,0)\"><Option type=\"Option\" version=\"(1,0)\" /></allm>");
            forceWrite = true;
        }

        return doc;
    }

    private static bool RepairOptionResolution(XmlElement opt, LaunchOptions flags, int boundW, int boundH,
        int workW, int workH)
    {
        bool forceWrite = false;
        XmlElement res = ProfileSettings.Child(opt, "Resolution", false);
        XmlElement mode = ProfileSettings.Child(opt, "ScreenMode", false);
        bool validMode = mode != null && mode.GetAttribute("type") == "uint32" &&
                         Array.IndexOf(new string[] { "0", "1", "2" }, mode.GetAttribute("value")) >= 0;
        int oldWidth, oldHeight;
        Match dimensions =
            Regex.Match(res == null ? "" : res.GetAttribute("value"), @"^\(\s*(\d+)\s*,\s*(\d+)\s*\)$");
        int maxW = validMode && mode.GetAttribute("value") != "0" ? boundW : workW;
        int maxH = validMode && mode.GetAttribute("value") != "0" ? boundH : workH;
        bool validRes = res != null && res.GetAttribute("type") == "int2" && dimensions.Success &&
                        int.TryParse(dimensions.Groups[1].Value, out oldWidth) &&
                        int.TryParse(dimensions.Groups[2].Value, out oldHeight) && oldWidth >= 640 &&
                        oldHeight >= 480 && oldWidth <= maxW && oldHeight <= maxH &&
                        IsEnumeratedDisplayMode(oldWidth, oldHeight);
        if (flags.Profile == "ultrabook-intel-cool-45fps" || flags.Profile == "ultrabook-igpu-cool-45fps" ||
            flags.Profile == "potato-512mb-720p-30fps")
        {
            int[,] sizes = { { 1280, 720 }, { 1366, 768 }, { 1280, 768 } };
            for (int candidateIndex = 0; candidateIndex < sizes.GetLength(0); ++candidateIndex)
            {
                int candidateWidth = sizes[candidateIndex, 0], candidateHeight = sizes[candidateIndex, 1];
                if (candidateWidth > maxW || candidateHeight > maxH ||
                    !IsEnumeratedDisplayMode(candidateWidth, candidateHeight))
                {
                    continue;
                }

                forceWrite |= ProfileSettings.SetOption(
                    opt, "Resolution", "int2", string.Format("({0}, {1} )", candidateWidth, candidateHeight));
                validRes = true;
                break;
            }
        }
        if (!validRes)
        {
            int safeW, safeH;
            PickStandardSafeResolution(workW, workH, out safeW, out safeH);
            forceWrite |= ProfileSettings.SetOption(opt, "Resolution", "int2",
                                                    string.Format("({0}, {1} )", safeW, safeH));
        }
        if (!validRes || !validMode)
        {
            forceWrite |= ProfileSettings.SetOption(opt, "ScreenMode", "uint32", "0");
        }

        return forceWrite;
    }

    private static void WriteUtf16LeXml(string path, XmlDocument doc)
    {
        string tmp =
            Path.Combine(Path.GetDirectoryName(path), ".option-" + Guid.NewGuid().ToString("N") + ".tmp");
        XmlWriterSettings settings = new XmlWriterSettings();
        settings.Encoding = new UnicodeEncoding(false, true);
        settings.Indent = false;
        settings.NewLineHandling = NewLineHandling.None;
        settings.OmitXmlDeclaration = !(doc.FirstChild is XmlDeclaration);
        try
        {
            using (XmlWriter xw = XmlWriter.Create(tmp, settings))
            {
                doc.Save(xw);
            }
            NativeMethods.SafeReplaceFile(tmp, path);
        }
        finally
        {
            TryDeleteOptionTempFile(tmp);
        }
    }

    private static void TryDeleteOptionTempFile(string path)
    {
        if (!File.Exists(path))
        {
            return;
        }
        try
        {
            File.Delete(path);
        }
        catch
        {
            FallbackJournal.Observe(FallbackKind.Closing);
        }
    }
}
}
