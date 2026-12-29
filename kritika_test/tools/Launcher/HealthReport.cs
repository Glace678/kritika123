// 【模块职责】兼容性与 P6 健康检查。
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

    private static int RunP6Combo(string root, LaunchOptions flags)
    {
        if (!LaunchOptions.IsP6Profile(flags.Profile))
        {
            throw new ArgumentException("Choose one of the four P6 profiles with --profile.");
        }

        string script = Path.Combine(root, "tools", "p6-combo.ps1");
        if (!File.Exists(script))
        {
            throw new FileNotFoundException("P6 preset adapter is missing.", script);
        }

        string system = Environment.GetFolderPath(Environment.SpecialFolder.System);
        string ps = Path.Combine(system, @"WindowsPowerShell\v1.0\powershell.exe");
        ProcessStartInfo start = new ProcessStartInfo(ps);
        start.UseShellExecute = false;
        start.Arguments =
            "-NoProfile -File \"" + script + "\" -Action " + flags.P6Combo + " -Profile " + flags.Profile;
        using (Process proc = Process.Start(start))
        {
            if (proc == null)
            {
                return 8;
            }

            proc.WaitForExit();
            return proc.ExitCode;
        }
    }

    private static bool CheckPhysicsFiles(string root, LaunchTrace trace)
    {
        bool complete = true;
        foreach (PhysicsModule module in ReadPhysicsFiles(root))
        {
            if (!module.ReleaseBytes.HasValue || module.ReleaseBytes.Value == 0)
            {
                complete = false;
            }

            if (trace != null && module.CheckedFiles.Count != 0)
            {
                trace.Mark("physx_checked_sibling");
            }
        }
        return complete;
    }

    private sealed class PhysicsModule
    {
        public string Name;
        public long? ReleaseBytes;
        public readonly List<string> CheckedFiles = new List<string>();
    }

    private static IEnumerable<PhysicsModule> ReadPhysicsFiles(string root)
    {
        foreach (string name in new string[] { "PhysXCore", "PhysXLoader", "PhysXCooking", "NxCharacter" })
        {
            FileInfo fileInfo = new FileInfo(Path.Combine(root, name + ".dll"));
            PhysicsModule module =
                new PhysicsModule { Name = name + ".dll",
                                    ReleaseBytes = fileInfo.Exists ? (long?)fileInfo.Length : null };
            foreach (string suffix in new string[] { "CHECKED.dll", "_CHECKED.dll" })
            {
                if (File.Exists(Path.Combine(root, name + suffix)))
                {
                    module.CheckedFiles.Add(name + suffix);
                }
            }

            yield return module;
        }
    }

    // Read-only PE32 header inspection. Null means no trusted x86 header, not "non-LAA".
    private static bool? ReadPe32Laa(string file)
    {
        try
        {
            using (BinaryReader reader = new BinaryReader(File.OpenRead(file)))
            {
                if (reader.BaseStream.Length < 64 || reader.ReadUInt16() != 0x5A4D)
                {
                    return null;
                }

                reader.BaseStream.Position = 60;
                uint off = reader.ReadUInt32();
                if (off < 64 || off > reader.BaseStream.Length - 26)
                {
                    return null;
                }

                reader.BaseStream.Position = off;
                if (reader.ReadUInt32() != 0x00004550 || reader.ReadUInt16() != 0x014C)
                {
                    return null;
                }

                reader.BaseStream.Position = off + 20;
                ushort optionalSize = reader.ReadUInt16();
                ushort traits = reader.ReadUInt16();
                if (optionalSize < 2 || off + 24L + optionalSize > reader.BaseStream.Length ||
                    reader.ReadUInt16() != 0x10B)
                {
                    return null;
                }

                return (traits & 0x0020) != 0;
            }
        }
        catch (IOException)
        {
            return null;
        }
        catch (UnauthorizedAccessException)
        {
            return null;
        }
    }

    private static bool ProfileIsValid(string root, LaunchOptions flags)
    {
        try
        {
            ProfileSettings.Read(root, flags);
            return true;
        }
        catch (IOException)
        {
            return false;
        }
        catch (UnauthorizedAccessException)
        {
            return false;
        }
        catch (FormatException)
        {
            return false;
        }
        catch (XmlException)
        {
            return false;
        }
    }

    private static string JsonBool(bool value)
    {
        return value ? "true" : "false";
    }

    // 系统字体名称按原文写入 JSON，不把非英语桌面的名称静默清空。
    internal static string ReportText(string value)
    {
        return Regex.Replace(value, @"[\x00-\x1f""\\]", match =>
            "\\u" + ((int)match.Value[0]).ToString("x4", CultureInfo.InvariantCulture));
    }

    // 诊断只创建新回执。目标已有旧报告或其他文件时返回约定的失败码，不覆盖。
    private static int WriteNewDiagnostic(string path, string json, int status)
    {
        try
        {
            using (var stream = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            using (var writer = new StreamWriter(stream, new UTF8Encoding(false)))
            {
                writer.Write(json);
            }
            return status;
        }
        catch (IOException)
        {
            Console.Error.WriteLine("诊断报告未写入，请选择新的可写文件。");
            return 9;
        }
        catch (UnauthorizedAccessException)
        {
            Console.Error.WriteLine("没有写入诊断报告的权限。");
            return 9;
        }
    }

    private static string JsonStrings(IEnumerable<string> values)
    {
        List<string> parts = new List<string>();
        foreach (string value in values)
        {
            // This helper is only used with validated profile names and fixed module suffixes.
            if (!Regex.IsMatch(value, "^[A-Za-z0-9_.-]+$"))
            {
                throw new FormatException("invalid diagnostic label");
            }

            parts.Add("\"" + value + "\"");
        }
        return "[" + string.Join(", ", parts.ToArray()) + "]";
    }

    private static void WriteP6Health(string output, string profile, bool selectedValid, bool complete,
                                      bool? laa, List<string> profiles, List<string> invalidProfiles,
                                      List<PhysicsModule> modules, bool debug)
    {
        // Use a fresh path. A diagnostic flag must not be able to overwrite option.xml or a saved report.
        using (StreamWriter writer = new StreamWriter(
                   new FileStream(output, FileMode.CreateNew, FileAccess.Write), new UTF8Encoding(false)))
        {
            writer.WriteLine("{");
            writer.WriteLine("  \"p6_health\": true,");
            writer.WriteLine("  \"selected_profile\": \"{0}\",", profile);
            writer.WriteLine("  \"selected_profile_valid\": {0},", JsonBool(selectedValid));
            writer.WriteLine("  \"installed_p6_profiles\": {0},", JsonStrings(profiles));
            writer.WriteLine("  \"invalid_p6_profiles\": {0},", JsonStrings(invalidProfiles));
            writer.WriteLine("  \"client_pe32_x86\": {0},", laa.HasValue ? "true" : "null");
            writer.WriteLine("  \"client_large_address_aware\": {0},",
                             laa.HasValue ? JsonBool(laa.Value) : "null");
            long limit = laa == true && Environment.Is64BitOperatingSystem ? 4294967296L : 2147483648L;
            writer.WriteLine("  \"nominal_virtual_address_limit_bytes\": {0},",
                             laa.HasValue ? limit.ToString(CultureInfo.InvariantCulture) : "null");
            writer.WriteLine("  \"physx_release_complete\": {0},", JsonBool(complete));
            writer.WriteLine("  \"physx_checked_coexists\": {0},", JsonBool(debug));
            writer.WriteLine("  \"physx_modules\": [");
            for (int moduleIndex = 0; moduleIndex < modules.Count; moduleIndex++)
            {
                PhysicsModule module = modules[moduleIndex];
                writer.WriteLine("    {{\"name\":\"{0}\",\"release_exists\":{1},\"release_bytes\":{2}," +
                                     "\"checked_siblings\":{3}}}{4}",
                                 module.Name, JsonBool(module.ReleaseBytes.HasValue),
                                 module.ReleaseBytes.HasValue
                                     ? module.ReleaseBytes.Value.ToString(CultureInfo.InvariantCulture)
                                     : "null",
                                 JsonStrings(module.CheckedFiles), moduleIndex + 1 < modules.Count ? "," : "");
            }
            writer.WriteLine("  ],");
            writer.WriteLine("  \"dll_scope\": \"presence and length only; runtime loading not tested\"");
            writer.WriteLine("}");
        }
    }

    private static void CollectProfileDiagnostics(string root, string familyDir, IEnumerable<string> profileNames,
        out List<string> valid, out List<string> invalid)
    {
        valid = new List<string>();
        invalid = new List<string>();
        foreach (string name in profileNames)
        {
            if (!File.Exists(Path.Combine(root, "profiles", familyDir, name + ".xml")))
            {
                continue;
            }

            if (ProfileIsValid(root, new LaunchOptions { Profile = name }))
            {
                valid.Add(name);
            }
            else
            {
                invalid.Add(name);
            }
        }
    }

    private static int RunP6Health(string root, LaunchOptions flags)
    {
        bool selectedValid = ProfileIsValid(root, flags);
        List<PhysicsModule> modules = new List<PhysicsModule>(ReadPhysicsFiles(root));
        bool complete =
            modules.TrueForAll(module => module.ReleaseBytes.HasValue && module.ReleaseBytes.Value > 0);
        if (!string.IsNullOrEmpty(flags.SelfTestOut))
        {
            List<string> profiles;
            List<string> invalidProfiles;
            CollectProfileDiagnostics(root, "p6", LaunchOptions.P6Profiles(), out profiles, out invalidProfiles);
            bool? laa = ReadPe32Laa(Path.Combine(root, "JFZR.exe"));
            bool debug =
                modules.Exists(module => module.ReleaseBytes.HasValue && module.CheckedFiles.Count > 0);
            WriteP6Health(flags.SelfTestOut, flags.Profile, selectedValid, complete, laa, profiles,
                          invalidProfiles, modules, debug);
        }
        if (!selectedValid)
        {
            return 9;
        }
        else
        {
            if (complete)
            {
                return 0;
            }
            else
            {
                return 7;
            }
        }
    }
}
}
