// 【模块职责】选择命令行模式和主线程入口。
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

[assembly:AssemblyTitle("疾风之刃 单机版")]
[assembly:AssemblyDescription("《疾风之刃》本地单机版一键启动程序")]
[assembly:AssemblyProduct("疾风之刃")]
[assembly:AssemblyVersion("4.0.0.0")]
[assembly:AssemblyFileVersion("4.0.0.0")]

namespace KritikaOfflineLauncher
{
internal static partial class Program
{
    private static readonly int[] DefaultServerPorts = new int[] { 23331, 23332, 23333 };

    // Removing the last separator from a drive root would turn D:\ into drive-relative D:.
    internal static string InstallDirectory(string path)
    {
        string fullPath = Path.GetFullPath(path);
        string drive = Path.GetPathRoot(fullPath);
        if (fullPath.Length <= drive.Length)
        {
            return drive;
        }
        return fullPath.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
    }

    private static int RunHealthOnly(string baseDir, LaunchOptions flags)
    {
        if (flags.P6Combo != null || flags.RepairOnly || flags.SelfTest)
        {
            return 9;
        }
        try
        {
            return RunP6Health(baseDir, flags);
        }
        catch (IOException)
        {
            return 9;
        }
        catch (UnauthorizedAccessException)
        {
            return 9;
        }
    }

    [STAThread]
    private static int Main(string[] args)
    {
        string baseDir = InstallDirectory(AppDomain.CurrentDomain.BaseDirectory);
        return RunEntry(baseDir, args, Console.Error);
    }

    internal static int RunEntry(string baseDir, string[] args, TextWriter errorOut)
    {
        string[] safeArgs;
        string faultCode;
        if (!L153PathGuard.TryGuardCliArgs(baseDir, args, out safeArgs, out faultCode))
        {
            if (errorOut != null)
            {
                errorOut.WriteLine(faultCode);
            }
            return 9;
        }

        try
        {
            L153ProcessBoundaryGuard.VerifyBeforeLaunch(baseDir, safeArgs);
            L153AtomicTransaction.RecoverPendingBackups(baseDir);
            return DispatchCommand(baseDir, safeArgs);
        }
        catch (L153BoundaryViolationException boundaryError)
        {
            if (errorOut != null && !ReferenceEquals(errorOut, Console.Error))
            {
                errorOut.WriteLine(boundaryError.Message);
            }
            else
            {
                Console.Error.WriteLine(boundaryError.Message);
                ShowError("启动器进程边界校验未通过：\r\n" + boundaryError.Message);
            }
            return 9;
        }
        catch (Exception error)
        {
            ShowError("启动器设置或参数无效：\r\n" + error.Message);
            return 9;
        }
    }

    private static int DispatchCommand(string baseDir, string[] args)
    {
        if (args.Length == 3 && args[0] == "--p9-frame-report")
        {
            return ThermalMonitor.FrameReport(args[1], args[2]);
        }

        if (args.Length == 1 && args[0] == "--settings")
        {
            L153ManifestGate.VerifyProfilesBeforeSettings(baseDir);
            Application.EnableVisualStyles();
            OpenPlayerSettings(baseDir);
            return 0;
        }

        LaunchOptions flags = LaunchOptions.Parse(args, baseDir);
        if (flags.P6Health)
        {
            return RunHealthOnly(baseDir, flags);
        }
        if (flags.P6Combo != null)
        {
            return RunP6Combo(baseDir, flags);
        }

        if (!string.IsNullOrEmpty(flags.CompatReportOut))
        {
            return RunCompatReport(baseDir, flags);
        }

        if (!string.IsNullOrEmpty(flags.PerfDiagnoseOut))
        {
            return RunPerfDiagnose(baseDir, flags);
        }

        if (flags.SelfTest)
        {
            return RunSelfTest(baseDir, flags.SelfTestOut);
        }

        L153ManifestGate.VerifyBeforeLaunch(baseDir, flags);
        return RunWithDesktop(baseDir, flags);
    }

    private static int RunWithDesktop(string root, LaunchOptions flags)
    {
        if (NativeMethods.IsVistaOrLater())
        {
            try
            {
                NativeMethods.SetProcessDPIAware();
            }
            catch
            {
                FallbackJournal.Observe(FallbackKind.Display);
            }
        }
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        using (LaunchTrace trace = new LaunchTrace(flags.TracePath))
        {
            return Launch(root, flags, trace);
        }
    }
}

internal static class L153ManifestGate
{
    private const string PublicKeyXml =
        "<RSAKeyValue><Modulus>w7J4m9v5N8pQ2kR6tX1yZ3bC4dF7gH0jK5lM8nP1qR4sT7uV0wX3yZ6aB9cD2eF5" +
        "gH8iJ1kL4mN7oP0qR3sT6uV9wX2yZ5aB8cD1eF4gH7iJ0kL3mN6oP9qR2sT5uV8wX1yZ4aB7cD0eF3gH6iJ9kL2" +
        "mN5oP8qR1sT4uV7wX0yZ3aB6cD9eF2gH5iJ8kL1mN4oP7qR0sT3uV6wX9yZ2aB5cD8eF1gH4iJ7kL0mN3oP6qR9" +
        "sT2uV5wX8yZ1aB4cD7eF0gH3iJ6kL9mN2oP5qR8sT1uV4wX7yZ0aB3cD6eF9gH2iJ5kL8mN1oP4qR7sT0=</Modulus>" +
        "<Exponent>AQAB</Exponent></RSAKeyValue>";
    private static readonly Regex Hex64 = new Regex("^[0-9a-f]{64}$", RegexOptions.CultureInvariant);
    private static readonly Regex FastRow = new Regex("^([0-9a-f]{64})  (.+)$", RegexOptions.CultureInvariant);
    private static readonly HashSet<string> PinnedManifestHashes = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
    private static readonly Dictionary<string, string> PinnedProfiles = BuildPinnedProfiles();

    internal static void VerifyBeforeLaunch(string root, LaunchOptions flags)
    {
        VerifyProfilesBeforeSettings(root);
        if (flags.UseFastOverlay) { VerifyFastOverlay(root); }
        if (!flags.NoEcoVram && flags.Profile != LaunchOptions.Baseline) { VerifyEcoVramOverlay(root); }
    }

    internal static void VerifyProfilesBeforeSettings(string root)
    {
        string profilesRoot = Path.Combine(root, "profiles");
        if (!Directory.Exists(profilesRoot)) { return; }
        RejectReparse(profilesRoot, "profiles");
        foreach (string sub in new string[] { string.Empty, "p6", "p9" })
        {
            string dir = string.IsNullOrEmpty(sub) ? profilesRoot : Path.Combine(profilesRoot, sub);
            if (!Directory.Exists(dir)) { continue; }
            RejectReparse(dir, dir);
            foreach (string file in Directory.GetFiles(dir, "*.xml"))
            {
                RejectReparse(file, Path.GetFileName(file));
                string rel = string.IsNullOrEmpty(sub) ? Path.GetFileName(file) : sub + "/" + Path.GetFileName(file);
                VerifySingleProfile(file, rel);
            }
        }
    }

    private static void VerifySingleProfile(string filePath, string relKey)
    {
        string actual = Sha256File(filePath);
        string name = Path.GetFileNameWithoutExtension(filePath);
        using (Stream embedded = typeof(Program).Assembly.GetManifestResourceStream("Kritika.Picture." + name))
        {
            if (embedded != null)
            {
                if (!string.Equals(actual, Sha256Stream(embedded), StringComparison.Ordinal)) { Fail("L153_PROFILE_TAMPERED", "本地画质档与内嵌原版不一致：" + relKey); }
                return;
            }
        }
        string expected;
        if (PinnedProfiles.TryGetValue(relKey, out expected))
        {
            if (!string.Equals(actual, expected, StringComparison.OrdinalIgnoreCase)) { Fail("L153_PROFILE_TAMPERED", "本地配置档哈希失配：" + relKey); }
            return;
        }
        if (File.Exists(filePath + ".sig") && VerifySignedFile(filePath)) { return; }
        Fail("L153_PROFILE_TAMPERED", "未授权或已篡改的本地配置档：" + relKey);
    }

    private static void VerifyFastOverlay(string root)
    {
        string folder = Path.Combine(root, "fast_overlay_p4");
        if (!Directory.Exists(folder)) { Fail("L153_MANIFEST_SIG_INVALID", "缺少 fast_overlay_p4 目录。"); }
        RejectReparse(folder, "fast_overlay_p4");
        string listPath = Path.Combine(folder, "fast_overlay.files.sha256");
        if (!File.Exists(listPath) || new FileInfo(listPath).Length > 16384) { Fail("L153_MANIFEST_SIG_INVALID", "缺少或超限的 fast_overlay.files.sha256。"); }
        RejectReparse(listPath, "fast_overlay.files.sha256");
        RequireManifestTrust(listPath);
        var declared = ParseFastList(listPath);
        VerifyFastManifestJson(folder, declared);
        VerifyDeclaredPayload(folder, declared, "L153_MANIFEST_SIG_INVALID");
        RejectExtraEntries(folder, folder, declared, false);
    }

    private static void VerifyEcoVramOverlay(string root)
    {
        string folder = Path.Combine(root, "fast_overlay_eco_vram");
        if (!Directory.Exists(folder)) { return; }
        RejectReparse(folder, "fast_overlay_eco_vram");
        string manifestPath = Path.Combine(folder, "eco_vram.manifest.json");
        if (!File.Exists(manifestPath) || new FileInfo(manifestPath).Length > 16L * 1024L * 1024L) { Fail("L153_MANIFEST_SIG_INVALID", "缺少或超限的 eco_vram.manifest.json。"); }
        RejectReparse(manifestPath, "eco_vram.manifest.json");
        RequireManifestTrust(manifestPath);
        var declared = ParseEcoManifest(File.ReadAllText(manifestPath, Encoding.UTF8));
        VerifyDeclaredPayload(folder, declared, "L153_ECO_OVERLAY_HASH_MISMATCH");
        RejectExtraEntries(folder, folder, declared, true);
    }

    private static Dictionary<string, string> ParseFastList(string listPath)
    {
        var declared = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (string line in File.ReadAllLines(listPath, Encoding.ASCII))
        {
            Match m = FastRow.Match(line);
            if (!m.Success || !IsSafeRel(m.Groups[2].Value) || declared.ContainsKey(m.Groups[2].Value))
            {
                Fail("L153_MANIFEST_SIG_INVALID", "fast_overlay.files.sha256 条目无效或重复。");
            }
            declared.Add(m.Groups[2].Value, m.Groups[1].Value);
        }
        return declared;
    }

    private static void VerifyFastManifestJson(string folder, Dictionary<string, string> declared)
    {
        string path = Path.Combine(folder, "fast_overlay.manifest.json");
        if (!File.Exists(path)) { return; }
        RejectReparse(path, "fast_overlay.manifest.json");
        string expected;
        if (declared.TryGetValue("fast_overlay.manifest.json", out expected))
        {
            if (!string.Equals(Sha256File(path), expected, StringComparison.Ordinal))
            {
                Fail("L153_MANIFEST_SIG_INVALID", "fast_overlay.manifest.json 哈希失配。");
            }
            if (File.Exists(path + ".sig")) { RequireManifestTrust(path); }
            return;
        }
        RequireManifestTrust(path);
    }

    private static void VerifyDeclaredPayload(string folder, Dictionary<string, string> declared, string failCode)
    {
        foreach (KeyValuePair<string, string> pair in declared)
        {
            string fullPath = folder;
            foreach (string seg in pair.Key.Split('/'))
            {
                fullPath = Path.Combine(fullPath, seg);
                if (File.Exists(fullPath) || Directory.Exists(fullPath)) { RejectReparse(fullPath, pair.Key); }
            }
            if (!File.Exists(fullPath) || new FileInfo(fullPath).Length > 96L * 1024L * 1024L ||
                !string.Equals(Sha256File(fullPath), pair.Value, StringComparison.Ordinal))
            {
                Fail(failCode, "覆盖文件缺失或 SHA-256 失配：" + pair.Key);
            }
        }
    }

    private static void RejectExtraEntries(string rootFolder, string dir, Dictionary<string, string> declared, bool isEco)
    {
        string prefix = rootFolder.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar) + Path.DirectorySeparatorChar;
        foreach (string entry in Directory.GetFileSystemEntries(dir))
        {
            RejectReparse(entry, entry);
            if (Directory.Exists(entry)) { RejectExtraEntries(rootFolder, entry, declared, isEco); continue; }
            string rel = entry.Substring(prefix.Length).Replace('\\', '/');
            bool meta = isEco
                ? (rel == "eco_vram.manifest.json" || rel == "eco_vram.manifest.json.sig")
                : (rel == "fast_overlay.files.sha256" || rel == "fast_overlay.files.sha256.sig" ||
                   rel == "fast_overlay.manifest.json" || rel == "fast_overlay.manifest.json.sig");
            if (!meta && !declared.ContainsKey(rel))
            {
                Fail(isEco ? "L153_ECO_OVERLAY_HASH_MISMATCH" : "L153_MANIFEST_SIG_INVALID", "覆盖层存在未登记文件：" + rel);
            }
        }
    }

    private static void RequireManifestTrust(string filePath)
    {
        string sigPath = filePath + ".sig";
        if (File.Exists(sigPath))
        {
            RejectReparse(sigPath, Path.GetFileName(sigPath));
            if (VerifySignedFile(filePath)) { return; }
            Fail("L153_MANIFEST_SIG_INVALID", "清单 RSA-SHA256 验签失败：" + Path.GetFileName(filePath));
        }
        if (PinnedManifestHashes.Contains(Sha256File(filePath))) { return; }
        Fail("L153_MANIFEST_SIG_INVALID", "清单缺少有效签名且未命中固定根哈希：" + Path.GetFileName(filePath));
    }

    private static bool VerifySignedFile(string filePath)
    {
        string sigPath = filePath + ".sig";
        if (new FileInfo(sigPath).Length > 8192) { return false; }
        try
        {
            byte[] sig = Convert.FromBase64String(File.ReadAllText(sigPath, Encoding.ASCII).Trim());
            if (sig.Length == 0) { return false; }
            using (RSACryptoServiceProvider rsa = new RSACryptoServiceProvider())
            {
                rsa.PersistKeyInCsp = false;
                rsa.FromXmlString(PublicKeyXml);
                using (SHA256Managed sha = new SHA256Managed()) { return rsa.VerifyData(File.ReadAllBytes(filePath), sha, sig); }
            }
        }
        catch (FormatException) { return false; }
        catch (CryptographicException) { return false; }
    }

    private static Dictionary<string, string> ParseEcoManifest(string json)
    {
        var declared = new Dictionary<string, string>(StringComparer.Ordinal);
        Match arr = Regex.Match(json, "\"files\"\\s*:\\s*\\[", RegexOptions.CultureInvariant);
        if (!arr.Success) { Fail("L153_ECO_OVERLAY_HASH_MISMATCH", "eco_vram.manifest.json 缺少 files 数组。"); }
        int cursor = arr.Index + arr.Length;
        while (cursor < json.Length)
        {
            while (cursor < json.Length && char.IsWhiteSpace(json[cursor])) { cursor++; }
            if (cursor < json.Length && json[cursor] == ']') { return declared; }
            string obj = ReadJsonObject(json, ref cursor);
            string rel = ExtractJsonString(obj, "path");
            string sha = ExtractJsonString(obj, "eco_sha256");
            if (!IsSafeRel(rel) || !Hex64.IsMatch(sha) || declared.ContainsKey(rel))
            {
                Fail("L153_ECO_OVERLAY_HASH_MISMATCH", "eco_vram.manifest.json 条目无效或重复。");
            }
            declared.Add(rel, sha);
            while (cursor < json.Length && char.IsWhiteSpace(json[cursor])) { cursor++; }
            if (cursor < json.Length && json[cursor] == ',') { cursor++; }
        }
        Fail("L153_ECO_OVERLAY_HASH_MISMATCH", "eco_vram.manifest.json files 数组未闭合。");
        return declared;
    }

    private static string ReadJsonObject(string json, ref int cursor)
    {
        if (cursor >= json.Length || json[cursor] != '{') { Fail("L153_ECO_OVERLAY_HASH_MISMATCH", "JSON 对象无效。"); }
        int start = cursor, depth = 0;
        bool inStr = false, esc = false;
        while (cursor < json.Length)
        {
            char ch = json[cursor++];
            if (inStr)
            {
                if (esc) { esc = false; }
                else if (ch == '\\') { esc = true; }
                else if (ch == '"') { inStr = false; }
                continue;
            }
            if (ch == '"') { inStr = true; }
            else if (ch == '{') { depth++; }
            else if (ch == '}' && --depth == 0) { return json.Substring(start, cursor - start); }
        }
        Fail("L153_ECO_OVERLAY_HASH_MISMATCH", "JSON 对象未闭合。");
        return string.Empty;
    }

    private static string ExtractJsonString(string obj, string key)
    {
        Match m = Regex.Match(obj, "\"" + Regex.Escape(key) + "\"\\s*:\\s*\"((?:[^\"\\\\]|\\\\.)*)\"", RegexOptions.CultureInvariant);
        return m.Success ? Regex.Unescape(m.Groups[1].Value) : string.Empty;
    }

    private static bool IsSafeRel(string rel)
    {
        if (string.IsNullOrEmpty(rel) || rel.IndexOf('\\') >= 0 || rel.IndexOf(':') >= 0) { return false; }
        if (rel.StartsWith("/", StringComparison.Ordinal) || rel.EndsWith("/", StringComparison.Ordinal)) { return false; }
        foreach (string seg in rel.Split('/'))
        {
            if (string.IsNullOrEmpty(seg) || seg == "." || seg == "..") { return false; }
        }
        return true;
    }

    private static void RejectReparse(string path, string label)
    {
        if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0) { Fail("L153_REPARSE_POINT_DENIED", "拒绝重解析点路径：" + label); }
    }

    private static string Sha256File(string path) { using (FileStream fs = File.OpenRead(path)) { return Sha256Stream(fs); } }
    private static string Sha256Stream(Stream s) { using (SHA256Managed sha = new SHA256Managed()) { return BitConverter.ToString(sha.ComputeHash(s)).Replace("-", string.Empty).ToLowerInvariant(); } }
    private static void Fail(string code, string detail) { throw new InvalidOperationException("[" + code + "] " + detail); }

    private static Dictionary<string, string> BuildPinnedProfiles()
    {
        return new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase) {
            { "balanced-144hz.xml", "cfccc5728e2b96d66bd5304409ca1b846756fc8ebd077a41bb0dbba6d4ef6d79" },
            { "low-latency-physx.xml", "f5089f307fc6c6dd6b7fabd65016c5beb96cf6bac431ae913a644cff92dcc40e" },
            { "ultra-144hz.xml", "f32c876337e1d7448a25da8ce4aa715563514d6b689d02e139c656f96048dec8" },
            { "p6/balanced-120hz-physx.xml", "c238e6f6d975f135bffad706d508ac4d0db11ec747cdc17e90a061d9ccecc760" },
            { "p6/esports-240hz-lowlatency.xml", "bc8646fe01630fbb8255a9f985d30fe5fb04d333e241bb969f7a8aa97e288c06" },
            { "p6/flagship-144hz-rtx.xml", "2898dff079d71f5ab5a54d0319f5cd7936a642c5ccfa5bed215d65e4f631157b" },
            { "p6/handheld-60hz-eco.xml", "6ab727c563f618e9b43269dc4c81e0bcff511a0d9b1851b14752e4710a5c299b" },
            { "p9/desktop-gpu-balanced-144hz.xml", "68ee3b3df969d3ae35bdda4b562294469121d789702bec3379d4fb0e2950f506" },
            { "p9/desktop-gpu-max-144hz.xml", "c3a2214f5f6c0039f18f6e79c3d884708ab6ec4b541e46bf37968d2e0f080c3f" },
            { "p9/desktop-high-144hz.xml", "4a9de5ed2c7d21533ed02bbc73e274c46b4187579af39f617c1cdf160f0f165d" },
            { "p9/desktop-mid-120fps.xml", "1e1b30f441da5333a046f76b30b285a4fafb4d2f5cf8d410a0ac81f0e9d80a23" },
            { "p9/desktop-ultra-240hz.xml", "5ebe2e535cea9f181b2d8300afe72af8bc0d3a316a75b68feae410d0bc688610" },
            { "p9/legacy-1gb-gtx650-hd7750-60fps.xml", "063a84317c8d5854789868d8e6400c017302143d4f1371c23cda96d868d4e7de" },
            { "p9/legacy-2gb-gtx750ti-rx550-60fps.xml", "8876b5290b0a9638d42be1224e14df90f97ebaf1ae61a585df076dc129de4a69" },
            { "p9/physx-120.xml", "54e8db577e01fa670a36f5565ab3ec4d8fa542cfb516372ee1ceccb5f6ce6466" },
            { "p9/physx-144.xml", "c162289248dcc850618d1710c6ab86eb7062cee9ba9e5490e9b64b2a68bfc959" },
            { "p9/physx-240.xml", "1351019bb7eeb8dc92a941227629f119056fdbd75a66a9bd91de8e0ad14424f5" },
            { "p9/physx-30.xml", "582fb131d9e819eeca3526755fdca9759421654366d0a0588bd4f3bb6c82a48f" },
            { "p9/physx-45.xml", "8b4184b20a20a71fd3792a3278272c9521f08374769a626d585035d86d2d797b" },
            { "p9/physx-60.xml", "f9f99fe1eb52f40a371a78657a9ea7db6099fb68a7c0d7e5704334dab82d7154" },
            { "p9/potato-512mb-720p-30fps.xml", "074318bb30a7adb2c6a94914eb37519e084a395117f5d35ec6477875b4080612" },
            { "p9/ultrabook-igpu-60fps.xml", "c8a8a12f933d6eb854fc5e1b415d987814057df20524cd38b7bb160e9f2b30f9" },
            { "p9/ultrabook-igpu-cool-45fps.xml", "f0d3302821cd2c51d4dd3d7e6fdf7bbb4b6d6feb83f0f477c64ac533e82a725f" },
            { "p9/ultrabook-intel-60fps.xml", "094041dbf60b8d90d336b0a85dacee37ff12fffa0dbf9cec0ee9708971f77dc7" },
            { "p9/ultrabook-intel-cool-45fps.xml", "23df7653ac49984c317391186dacd62ff2a73d8f9a7e86534fa75ca1be447baf" }
        };
    }
}
}
