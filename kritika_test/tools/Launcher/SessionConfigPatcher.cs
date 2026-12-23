// 【模块职责】构造会话私有配置并核对覆盖表。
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
internal sealed partial class ProfileSettings
{

    public static bool HasEcoVramOverlay(string root)
    {
        try
        {
            string folder = Path.Combine(root, EcoVramDirectory);
            string manifest = Path.Combine(folder, "eco_vram.manifest.json");
            return Directory.Exists(folder) &&
                   (File.GetAttributes(folder) & FileAttributes.ReparsePoint) == 0 && File.Exists(manifest) &&
                   (File.GetAttributes(manifest) & FileAttributes.ReparsePoint) == 0;
        }
        catch (IOException)
        {
            FallbackJournal.Observe(FallbackKind.FileRead);
            return false;
        }
        catch (UnauthorizedAccessException)
        {
            FallbackJournal.Observe(FallbackKind.FileRead);
            return false;
        }
    }

    public string CreateSessionConfig(string source, string root, LaunchOptions flags, int? physxOverrideHz,
                                      string remoteHost, int wsPort, out bool ecoVramMounted,
                                      out string sessionWorldList)
    {
        ecoVramMounted = false;
        sessionWorldList = null;
        bool hasRemote = !string.IsNullOrEmpty(remoteHost);
        bool wantEcoVram = !flags.NoEcoVram && flags.Profile != LaunchOptions.Baseline &&
                           P9Adapter.Eco(flags.Profile) && HasEcoVramOverlay(root);
        if (System == null && flags.Profile != LaunchOptions.Baseline && !flags.UseFastOverlay &&
            !flags.Diagnostic && !physxOverrideHz.HasValue && !wantEcoVram && !hasRemote)
        {
            return null;
        }

        XmlDocument doc = ReadXml(source, 4 * MiB);
        XmlElement cfg = doc.DocumentElement;
        if (cfg == null || cfg.Name != "config")
        {
            throw new FormatException("原有 systemconfig.xml 不是有效 config。");
        }

        ApplySessionSystemValues(cfg, flags, physxOverrideHz);
        if (hasRemote)
        {
            ConfigureRemoteWorld(cfg, root, remoteHost, wsPort, out sessionWorldList);
        }
        ecoVramMounted = ApplySessionMounts(cfg, flags, wantEcoVram);
        ApplySessionLogging(cfg, flags);
        return WriteSessionConfig(root, doc);
    }

    private void ApplySessionSystemValues(XmlElement cfg, LaunchOptions flags, int? physxOverrideHz)
    {
        if (System != null)
        {
            foreach (XmlElement section in Elements(System))
            {
                XmlElement to = Child(cfg, section.Name, true);
                foreach (XmlElement val in Elements(section))
                {
                    Child(to, val.Name, true).SetAttribute("value", val.GetAttribute("value"));
                }
            }
        }

        if (physxOverrideHz.HasValue && flags.Profile != LaunchOptions.Baseline)
        {
            XmlElement physx = Child(cfg, "Physx", true);
            Child(physx, "timestepinverse", true)
                .SetAttribute("value", physxOverrideHz.Value.ToString(CultureInfo.InvariantCulture));
        }
    }

    private static void ConfigureRemoteWorld(XmlElement cfg, string root, string remoteHost,
        int wsPort, out string sessionWorldList)
    {
        XmlElement gw = Child(cfg, "gateway", true);
        Child(gw, "ip", true).SetAttribute("value", remoteHost);
        XmlElement pub = Child(cfg, "publisher_tencent", false);
        if (pub != null)
        {
            Child(pub, "serverip", true).SetAttribute("value", remoteHost);
        }

        string wlName = ".p4-worldlist-" + Guid.NewGuid().ToString("N") + ".xml";
        string wlPath = Path.Combine(root, wlName);
        string wlXml = "<?xml version=\"1.0\" encoding=\"utf-8\"?>\r\n" + "<allm>\r\n" +
                       "  <WorldStatusServerList type=\"array\">\r\n" +
                       "    <item type=\"WorldStatusServiceInfo\">\r\n" +
                       "      <WorldNumber type=\"int\" value=\"1\" />\r\n" +
                       "      <WorldName type=\"wstring\" value=\"疾风之刃\" />\r\n" +
                       "      <WorldStatusServiceAddress type=\"wstring\" value=\"" + remoteHost + ":" +
                       wsPort.ToString(CultureInfo.InvariantCulture) + "\" />\r\n" + "    </item>\r\n" +
                       "  </WorldStatusServerList>\r\n" + "</allm>\r\n";
        File.WriteAllText(wlPath, wlXml, new UTF8Encoding(false));
        sessionWorldList = wlPath;
        XmlElement dev = Child(cfg, "dev", true);
        Child(dev, "worldlisturl", true).SetAttribute("value", wlName);
    }

    private static bool ApplySessionMounts(XmlElement cfg, LaunchOptions flags, bool wantEcoVram)
    {
        XmlElement resource = Child(cfg, "resource", false);
        if (resource != null && (flags.Profile == LaunchOptions.Baseline || flags.UseFastOverlay))
        {
            XmlElement previous = Child(resource, "path_6", false);
            if (previous != null)
            {
                string value = previous.GetAttribute("value");
                if (!OneOf(value, "", "fast_overlay", FastDirectory))
                {
                    throw new FormatException("path_6 已被自定义挂载占用；不会覆盖用户原有资源。");
                }

                resource.RemoveChild(previous);
            }
            if (flags.UseFastOverlay)
            {
                Child(resource, "path_6", true).SetAttribute("value", FastDirectory);
            }
        }
        else if (flags.UseFastOverlay)
        {
            throw new FormatException("原配置没有资源挂载区。");
        }

        if (resource != null && wantEcoVram)
        {
            XmlElement prev8 = Child(resource, "path_8", false);
            if (prev8 == null || OneOf(prev8.GetAttribute("value"), "", EcoVramDirectory))
            {
                Child(resource, "path_8", true).SetAttribute("value", EcoVramDirectory);
                return true;
            }
        }
        return false;
    }

    private static void ApplySessionLogging(XmlElement cfg, LaunchOptions flags)
    {
        if (flags.Diagnostic)
        {
            XmlElement logging = Child(cfg, "logging", true);
            Child(logging, "enable", true).SetAttribute("value", "true");
            Child(logging, "debuglogenable", true).SetAttribute("value", "true");
            Child(logging, "debuglogfilebasename_client", true).SetAttribute("value", flags.DiagnosticFile);
            // Never turn on packet or UI tracing that could include sensitive data.
        }
        else
        {
            XmlElement logging = Child(cfg, "logging", false);
            if (logging != null)
            {
                // Prevent disk log flushes from stalling the DX9 render thread in normal play.
                Child(logging, "enable", true).SetAttribute("value", "false");
                Child(logging, "debuglogenable", true).SetAttribute("value", "false");
                Child(logging, "uidebuglogenable", true).SetAttribute("value", "false");
                Child(logging, "uilogenable", true).SetAttribute("value", "false");
            }
        }
    }

    private static string WriteSessionConfig(string root, XmlDocument doc)
    {
        string path = Path.Combine(root, ".p4-session-" + Guid.NewGuid().ToString("N") + ".xml");
        try
        {
            using (FileStream stream =
                       new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                doc.Save(stream);
            }

            return path;
        }
        catch
        {
            if (File.Exists(path))
            {
                File.Delete(path);
            }
            throw;
        }
    }

    private static void VerifyFastOverlay(string root)
    {
        string folder = Path.Combine(root, FastDirectory);
        if (Directory.Exists(folder) && (File.GetAttributes(folder) & FileAttributes.ReparsePoint) != 0)
        {
            throw new IOException("优化覆盖层不能是重解析点。");
        }

        string list = Path.Combine(folder, "fast_overlay.files.sha256");
        if (!File.Exists(list) || new FileInfo(list).Length > 16384 ||
            (File.GetAttributes(list) & FileAttributes.ReparsePoint) != 0)
        {
            throw new IOException("优化覆盖层未生成或清单无效。");
        }

        HashSet<string> seen = new HashSet<string>(StringComparer.Ordinal);
        foreach (string line in File.ReadAllLines(list, Encoding.ASCII))
        {
            Match checksumEntry = Regex.Match(line, "^([0-9a-f]{64})  (.+)$", RegexOptions.CultureInvariant);
            if (!checksumEntry.Success || !SupportedFastPaths.Contains(checksumEntry.Groups[2].Value) ||
                !seen.Add(checksumEntry.Groups[2].Value))
            {
                throw new FormatException("优化覆盖层清单有重复或非授权路径。");
            }

            string fullPath = folder;
            foreach (string part in checksumEntry.Groups[2].Value.Split('/'))
            {
                fullPath = Path.Combine(fullPath, part);
                if ((File.GetAttributes(fullPath) & FileAttributes.ReparsePoint) != 0)
                {
                    throw new IOException("禁止链接型覆盖文件。");
                }
            }
            if (new FileInfo(fullPath).Length > 96L * MiB)
            {
                throw new IOException("优化覆盖文件超过大小限制。");
            }

            using (SHA256 hash = SHA256.Create())
            {
                using (FileStream stream = File.OpenRead(fullPath))
                {
                    string got =
                        BitConverter.ToString(hash.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
                    if (got != checksumEntry.Groups[1].Value)
                    {
                        throw new IOException("优化覆盖文件未通过哈希校验。");
                    }
                }
            }
        }
        if (!seen.Contains("PerformanceStateReferenceTable.xml") || !seen.Contains("DefaultHigh.xml") ||
            !seen.Contains("DefaultMedium.xml") || !seen.Contains("DefaultLow.xml") ||
            seen.Contains("Database/FontConfig.txt") != seen.Contains("Database/FontConfig_zh-Hans.txt"))
        {
            throw new FormatException("优化覆盖层缺少配对资源或预设。");
        }

        // A verified list alone must not silently allow an unrelated file to win path_6 lookup.
        foreach (string entry in Directory.GetFileSystemEntries(folder))
        {
            string name = Path.GetFileName(entry);
            if ((File.GetAttributes(entry) & FileAttributes.ReparsePoint) != 0)
            {
                throw new IOException("拒绝链接型覆盖层条目。");
            }

            if (Directory.Exists(entry))
            {
                if (name != "Database")
                {
                    throw new IOException("覆盖层存在未声明的目录。");
                }

                foreach (string child in Directory.GetFileSystemEntries(entry))
                {
                    if (Directory.Exists(child) || !seen.Contains("Database/" + Path.GetFileName(child)) ||
                        (File.GetAttributes(child) & FileAttributes.ReparsePoint) != 0)
                    {
                        throw new IOException("覆盖层存在未声明的条目。");
                    }
                }
            }
            else if (name != "fast_overlay.files.sha256" && name != "fast_overlay.manifest.json" &&
                     !seen.Contains(name))
            {
                throw new IOException("覆盖层存在未声明的文件。");
            }
        }
    }
}
}
