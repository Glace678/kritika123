// 【模块职责】对覆盖层清单、Eco VRAM 载荷与本地 profiles/*.xml 执行离线 RSA-SHA256 验签与哈希门禁。
// 【上游入口与下游输出】供启动器入口守卫与回归测试调用，只读校验磁盘目录与内嵌资源并返回结构化故障码。
// 【线程模型与不变量】无共享可变状态、不修改磁盘文件；所有路径校验均阻断重解析点与目录逃逸。
// 【安全修改指南（供人类与轻量 AI 阅读）】保持严格 C# 5.0 与 .NET 4.0 API，修改后复测伪造清单、篡改 DDS 与重解析点用例。
using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;

namespace KritikaOfflineLauncher
{
public static class L153ErrorCodes
{
    public const string ManifestSigInvalid = "L153_MANIFEST_SIG_INVALID";
    public const string EcoOverlayHashMismatch = "L153_ECO_OVERLAY_HASH_MISMATCH";
    public const string ProfileTampered = "L153_PROFILE_TAMPERED";
    public const string ReparsePointDenied = "L153_REPARSE_POINT_DENIED";
}

public sealed class L153VerificationResult
{
    public readonly bool Ok;
    public readonly string ErrorCode;
    public readonly string Detail;
    private L153VerificationResult(bool ok, string errorCode, string detail) { Ok = ok; ErrorCode = errorCode; Detail = detail; }
    public static L153VerificationResult Pass() { return new L153VerificationResult(true, string.Empty, string.Empty); }
    public static L153VerificationResult Fail(string code, string detail) { return new L153VerificationResult(false, code, detail); }
}

public sealed class L153TrustConfig
{
    // Pinned offline RSA-2048 public key (256-byte modulus, exponent AQAB; private key kept out of repository).
    public const string DefaultPublicKeyXml =
        "<RSAKeyValue><Modulus>mQdN6+1jtgRL9IXvrJ1HyNmz4mfZU64NKdXiKM6J8ohtRQTSrZTT8r5xoWGi40MLOjN4gfXzdhn13EcnfaVwdB" +
        "CsvspsPa6gHV3tJAfBsLeokFbw2cDi03Sr/vCg3vej8GsQOQIf31u8rl6vOoMSe33KJGBB/grZ6t5ogOteoyNf" +
        "Gv2pHfXxeDfOz3RsSfMr9hpXrT4ZUyKwaUTqvxutVKCQF3hwQSIHugWhTsI5bJx41PyNxLkCtiOZDYm65ZYN6t" +
        "Ax87WF9mZCIPtDSAKGUFtOArYAw/TIYSXLVb1N2Q0BYtpIwKMSBE6aBdqmSpLK4tUMbeYzpG1l8u8/WZlQlQ==</Modulus>" +
        "<Exponent>AQAB</Exponent></RSAKeyValue>";
    public string RsaPublicKeyXml = DefaultPublicKeyXml;
    public HashSet<string> PinnedManifestHashes = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
    public Dictionary<string, string> PinnedProfileHashes = CreateDefaultProfileHashes();
    public Assembly ResourceAssembly = typeof(L153TrustConfig).Assembly;
    public Func<string, FileAttributes> AttributeReader = File.GetAttributes;

    public static Dictionary<string, string> CreateDefaultProfileHashes()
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
            { "p9/physx-120.xml", "3ac562cfb4609550ba69baab4718e303e05efbccb96604aaf45619f330a7c089" },
            { "p9/physx-144.xml", "a2682554e4827e680af5120f1223a85997bf304883b0415d3daac18b76582790" },
            { "p9/physx-240.xml", "c543e369e4c40369bf4e4899567b52358bb88ecb230b516b4a4110b6cc292153" },
            { "p9/physx-30.xml", "28c7aa9cc19333c08403a11c0074a418d0a12c68ba77bb15a00258073f988b86" },
            { "p9/physx-45.xml", "541a525a0584352a81a0e11238772931f23845436ee32f2d1a7e14672ec15edc" },
            { "p9/physx-60.xml", "e3beb396d39412e9e7a1908e14a23fd72adf67055765e5aa63860eb8acb9cc5d" },
            { "p9/potato-512mb-720p-30fps.xml", "074318bb30a7adb2c6a94914eb37519e084a395117f5d35ec6477875b4080612" },
            { "p9/ultrabook-igpu-60fps.xml", "c8a8a12f933d6eb854fc5e1b415d987814057df20524cd38b7bb160e9f2b30f9" },
            { "p9/ultrabook-igpu-cool-45fps.xml", "f0d3302821cd2c51d4dd3d7e6fdf7bbb4b6d6feb83f0f477c64ac533e82a725f" },
            { "p9/ultrabook-intel-60fps.xml", "094041dbf60b8d90d336b0a85dacee37ff12fffa0dbf9cec0ee9708971f77dc7" },
            { "p9/ultrabook-intel-cool-45fps.xml", "23df7653ac49984c317391186dacd62ff2a73d8f9a7e86534fa75ca1be447baf" }
        };
    }
}

public static class L153ManifestVerifier
{
    private const long MaxManifestBytes = 16L * 1024L * 1024L;
    private const long MaxFastListBytes = 16384L;
    private const long MaxSigBytes = 8192L;
    private const long MaxOverlayFileBytes = 96L * 1024L * 1024L;
    private const string FastOverlayDir = "fast_overlay_p4";
    private const string EcoVramDir = "fast_overlay_eco_vram";
    private static readonly Regex Sha256Hex = new Regex("^[0-9a-f]{64}$", RegexOptions.CultureInvariant);
    private static readonly Regex FastEntry = new Regex("^([0-9a-f]{64})  (.+)$", RegexOptions.CultureInvariant);

    public static L153VerificationResult VerifyAll(
        string root, bool requireFastOverlay, bool checkEcoVram, L153TrustConfig config)
    {
        L153TrustConfig cfg = config ?? new L153TrustConfig();
        L153VerificationResult result = VerifyLocalProfiles(root, cfg);
        if (!result.Ok) { return result; }
        if (requireFastOverlay)
        {
            result = VerifyFastOverlay(root, true, cfg);
            if (!result.Ok) { return result; }
        }
        return checkEcoVram ? VerifyEcoVramOverlay(root, cfg) : L153VerificationResult.Pass();
    }

    public static L153VerificationResult VerifyEcoVramOverlay(string root, L153TrustConfig config)
    {
        L153TrustConfig cfg = config ?? new L153TrustConfig();
        string folder = Path.Combine(root, EcoVramDir);
        if (!Directory.Exists(folder)) { return L153VerificationResult.Pass(); }
        if (IsReparsePoint(folder, cfg)) { return L153VerificationResult.Fail(L153ErrorCodes.ReparsePointDenied, "Eco VRAM 目录为重解析点。"); }
        string manifestPath = Path.Combine(folder, "eco_vram.manifest.json");
        if (!File.Exists(manifestPath) || new FileInfo(manifestPath).Length > MaxManifestBytes)
        {
            return L153VerificationResult.Fail(L153ErrorCodes.ManifestSigInvalid, "缺少或超限的 eco_vram.manifest.json。");
        }
        if (IsReparsePoint(manifestPath, cfg)) { return L153VerificationResult.Fail(L153ErrorCodes.ReparsePointDenied, "eco_vram.manifest.json 为重解析点。"); }
        L153VerificationResult trust = VerifyManifestTrust(manifestPath, cfg);
        if (!trust.Ok) { return trust; }
        Dictionary<string, string> declared;
        string parseError;
        if (!TryParseEcoManifest(File.ReadAllText(manifestPath, Encoding.UTF8), out declared, out parseError))
        {
            return L153VerificationResult.Fail(L153ErrorCodes.EcoOverlayHashMismatch, parseError);
        }
        return VerifyDeclaredFiles(folder, declared, cfg, true);
    }

    public static L153VerificationResult VerifyFastOverlay(string root, bool required, L153TrustConfig config)
    {
        L153TrustConfig cfg = config ?? new L153TrustConfig();
        string folder = Path.Combine(root, FastOverlayDir);
        if (!Directory.Exists(folder))
        {
            return required
                ? L153VerificationResult.Fail(L153ErrorCodes.ManifestSigInvalid, "缺少 fast_overlay_p4 目录。")
                : L153VerificationResult.Pass();
        }
        if (IsReparsePoint(folder, cfg)) { return L153VerificationResult.Fail(L153ErrorCodes.ReparsePointDenied, "fast_overlay_p4 目录为重解析点。"); }
        string listPath = Path.Combine(folder, "fast_overlay.files.sha256");
        if (!File.Exists(listPath) || new FileInfo(listPath).Length > MaxFastListBytes)
        {
            return L153VerificationResult.Fail(L153ErrorCodes.ManifestSigInvalid, "缺少或超限的 fast_overlay.files.sha256。");
        }
        if (IsReparsePoint(listPath, cfg)) { return L153VerificationResult.Fail(L153ErrorCodes.ReparsePointDenied, "fast_overlay.files.sha256 为重解析点。"); }
        L153VerificationResult trust = VerifyManifestTrust(listPath, cfg);
        if (!trust.Ok) { return trust; }
        return VerifyFastEntries(folder, listPath, cfg);
    }

    public static L153VerificationResult VerifyLocalProfiles(string root, L153TrustConfig config)
    {
        L153TrustConfig cfg = config ?? new L153TrustConfig();
        string profilesRoot = Path.Combine(root, "profiles");
        if (!Directory.Exists(profilesRoot)) { return L153VerificationResult.Pass(); }
        if (IsReparsePoint(profilesRoot, cfg)) { return L153VerificationResult.Fail(L153ErrorCodes.ReparsePointDenied, "profiles 目录为重解析点。"); }
        foreach (string sub in new string[] { string.Empty, "p6", "p9" })
        {
            L153VerificationResult check = VerifyProfileDirectory(profilesRoot, sub, cfg);
            if (!check.Ok) { return check; }
        }
        return L153VerificationResult.Pass();
    }

    public static string ComputeFileSha256(string path)
    {
        using (FileStream stream = File.OpenRead(path)) { return ComputeStreamSha256(stream); }
    }

    public static string ComputeStreamSha256(Stream stream)
    {
        using (SHA256Managed sha = new SHA256Managed())
        {
            return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", string.Empty).ToLowerInvariant();
        }
    }

    public static bool VerifyRsaSha256(byte[] payload, byte[] signature, string publicKeyXml)
    {
        if (payload == null || signature == null || signature.Length == 0 || string.IsNullOrEmpty(publicKeyXml)) { return false; }
        try
        {
            using (RSACryptoServiceProvider rsa = new RSACryptoServiceProvider())
            {
                rsa.PersistKeyInCsp = false;
                rsa.FromXmlString(publicKeyXml);
                using (SHA256Managed sha = new SHA256Managed()) { return rsa.VerifyData(payload, sha, signature); }
            }
        }
        catch (CryptographicException) { return false; }
    }

    private static L153VerificationResult VerifyManifestTrust(string filePath, L153TrustConfig cfg)
    {
        string sigPath = filePath + ".sig";
        if (File.Exists(sigPath))
        {
            if (IsReparsePoint(sigPath, cfg)) { return L153VerificationResult.Fail(L153ErrorCodes.ReparsePointDenied, "签名文件为重解析点。"); }
            if (new FileInfo(sigPath).Length > MaxSigBytes) { return L153VerificationResult.Fail(L153ErrorCodes.ManifestSigInvalid, "签名文件超限。"); }
            byte[] sigBytes;
            if (!TryDecodeBase64(File.ReadAllText(sigPath, Encoding.ASCII).Trim(), out sigBytes))
            {
                return L153VerificationResult.Fail(L153ErrorCodes.ManifestSigInvalid, "签名 Base64 无效。");
            }
            return VerifyRsaSha256(File.ReadAllBytes(filePath), sigBytes, cfg.RsaPublicKeyXml)
                ? L153VerificationResult.Pass()
                : L153VerificationResult.Fail(L153ErrorCodes.ManifestSigInvalid, "清单 RSA-SHA256 验签失败：" + Path.GetFileName(filePath));
        }
        string hash = ComputeFileSha256(filePath);
        if (cfg.PinnedManifestHashes != null && cfg.PinnedManifestHashes.Contains(hash))
        {
            return L153VerificationResult.Pass();
        }
        return L153VerificationResult.Fail(L153ErrorCodes.ManifestSigInvalid, "清单缺少有效签名且未命中固定根哈希：" + Path.GetFileName(filePath));
    }

    private static L153VerificationResult VerifyFastEntries(string folder, string listPath, L153TrustConfig cfg)
    {
        var declared = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (string line in File.ReadAllLines(listPath, Encoding.ASCII))
        {
            Match m = FastEntry.Match(line);
            if (!m.Success || !IsSafeRelativePath(m.Groups[2].Value) || declared.ContainsKey(m.Groups[2].Value))
            {
                return L153VerificationResult.Fail(L153ErrorCodes.ManifestSigInvalid, "fast_overlay.files.sha256 条目无效或重复。");
            }
            declared.Add(m.Groups[2].Value, m.Groups[1].Value);
        }
        L153VerificationResult manifestCheck = VerifyFastManifestJson(folder, declared, cfg);
        if (!manifestCheck.Ok) { return manifestCheck; }
        return VerifyDeclaredFiles(folder, declared, cfg, false);
    }

    private static L153VerificationResult VerifyFastManifestJson(
        string folder, Dictionary<string, string> declared, L153TrustConfig cfg)
    {
        string manifestJson = Path.Combine(folder, "fast_overlay.manifest.json");
        if (!File.Exists(manifestJson)) { return L153VerificationResult.Pass(); }
        if (IsReparsePoint(manifestJson, cfg)) { return L153VerificationResult.Fail(L153ErrorCodes.ReparsePointDenied, "fast_overlay.manifest.json 为重解析点。"); }
        string expectedHash;
        if (declared.TryGetValue("fast_overlay.manifest.json", out expectedHash))
        {
            if (!string.Equals(ComputeFileSha256(manifestJson), expectedHash, StringComparison.Ordinal))
            {
                return L153VerificationResult.Fail(L153ErrorCodes.ManifestSigInvalid, "fast_overlay.manifest.json 哈希失配。");
            }
            return File.Exists(manifestJson + ".sig") ? VerifyManifestTrust(manifestJson, cfg) : L153VerificationResult.Pass();
        }
        return VerifyManifestTrust(manifestJson, cfg);
    }

    private static L153VerificationResult VerifyDeclaredFiles(
        string folder, Dictionary<string, string> declared, L153TrustConfig cfg, bool isEco)
    {
        string failCode = isEco ? L153ErrorCodes.EcoOverlayHashMismatch : L153ErrorCodes.ManifestSigInvalid;
        foreach (KeyValuePair<string, string> pair in declared)
        {
            string fullPath;
            L153VerificationResult pathCheck = ResolveSafePath(folder, pair.Key, cfg, failCode, out fullPath);
            if (!pathCheck.Ok) { return pathCheck; }
            if (!File.Exists(fullPath) || new FileInfo(fullPath).Length > MaxOverlayFileBytes)
            {
                return L153VerificationResult.Fail(failCode, "覆盖文件缺失或超限：" + pair.Key);
            }
            if (!string.Equals(ComputeFileSha256(fullPath), pair.Value, StringComparison.Ordinal))
            {
                return L153VerificationResult.Fail(failCode, "覆盖文件 SHA-256 失配：" + pair.Key);
            }
        }
        return RejectUndeclaredEntries(folder, folder, declared, cfg, isEco);
    }

    private static L153VerificationResult VerifyProfileDirectory(string profilesRoot, string subDir, L153TrustConfig cfg)
    {
        string dir = string.IsNullOrEmpty(subDir) ? profilesRoot : Path.Combine(profilesRoot, subDir);
        if (!Directory.Exists(dir)) { return L153VerificationResult.Pass(); }
        if (IsReparsePoint(dir, cfg)) { return L153VerificationResult.Fail(L153ErrorCodes.ReparsePointDenied, "配置档目录为重解析点：" + dir); }
        foreach (string file in Directory.GetFiles(dir, "*.xml"))
        {
            if (IsReparsePoint(file, cfg)) { return L153VerificationResult.Fail(L153ErrorCodes.ReparsePointDenied, "配置档文件为重解析点：" + Path.GetFileName(file)); }
            string relKey = string.IsNullOrEmpty(subDir) ? Path.GetFileName(file) : subDir + "/" + Path.GetFileName(file);
            L153VerificationResult check = VerifySingleProfileXml(file, relKey, cfg);
            if (!check.Ok) { return check; }
        }
        return L153VerificationResult.Pass();
    }

    private static L153VerificationResult VerifySingleProfileXml(string filePath, string relKey, L153TrustConfig cfg)
    {
        string actualHash = ComputeFileSha256(filePath);
        string profileName = Path.GetFileNameWithoutExtension(filePath);
        if (cfg.ResourceAssembly != null)
        {
            using (Stream embedded = cfg.ResourceAssembly.GetManifestResourceStream("Kritika.Picture." + profileName))
            {
                if (embedded != null)
                {
                    return string.Equals(actualHash, ComputeStreamSha256(embedded), StringComparison.Ordinal)
                        ? L153VerificationResult.Pass()
                        : L153VerificationResult.Fail(L153ErrorCodes.ProfileTampered, "本地画质档与内嵌原版不一致：" + relKey);
                }
            }
        }
        string pinnedHash;
        if (cfg.PinnedProfileHashes != null && cfg.PinnedProfileHashes.TryGetValue(relKey, out pinnedHash))
        {
            return string.Equals(actualHash, pinnedHash, StringComparison.OrdinalIgnoreCase)
                ? L153VerificationResult.Pass()
                : L153VerificationResult.Fail(L153ErrorCodes.ProfileTampered, "本地配置档哈希失配：" + relKey);
        }
        if (File.Exists(filePath + ".sig") && VerifyManifestTrust(filePath, cfg).Ok) { return L153VerificationResult.Pass(); }
        return L153VerificationResult.Fail(L153ErrorCodes.ProfileTampered, "未授权或已篡改的本地配置档：" + relKey);
    }

    private static L153VerificationResult RejectUndeclaredEntries(
        string rootFolder, string currentDir, Dictionary<string, string> declared, L153TrustConfig cfg, bool isEco)
    {
        foreach (string entry in Directory.GetFileSystemEntries(currentDir))
        {
            if (IsReparsePoint(entry, cfg)) { return L153VerificationResult.Fail(L153ErrorCodes.ReparsePointDenied, "覆盖层包含重解析点：" + entry); }
            if (Directory.Exists(entry))
            {
                L153VerificationResult nested = RejectUndeclaredEntries(rootFolder, entry, declared, cfg, isEco);
                if (!nested.Ok) { return nested; }
                continue;
            }
            string rel = MakeRelativePosixPath(rootFolder, entry);
            if (!IsAllowedOverlayMeta(rel, isEco) && !declared.ContainsKey(rel))
            {
                string code = isEco ? L153ErrorCodes.EcoOverlayHashMismatch : L153ErrorCodes.ManifestSigInvalid;
                return L153VerificationResult.Fail(code, "覆盖层存在未登记的多余文件：" + rel);
            }
        }
        return L153VerificationResult.Pass();
    }

    private static bool IsAllowedOverlayMeta(string relPath, bool isEco)
    {
        if (isEco) { return relPath == "eco_vram.manifest.json" || relPath == "eco_vram.manifest.json.sig"; }
        return relPath == "fast_overlay.files.sha256" || relPath == "fast_overlay.files.sha256.sig" ||
               relPath == "fast_overlay.manifest.json" || relPath == "fast_overlay.manifest.json.sig";
    }

    private static L153VerificationResult ResolveSafePath(
        string folder, string relPath, L153TrustConfig cfg, string failCode, out string fullPath)
    {
        fullPath = folder;
        if (!IsSafeRelativePath(relPath)) { return L153VerificationResult.Fail(failCode, "非法相对路径：" + relPath); }
        foreach (string segment in relPath.Split('/'))
        {
            fullPath = Path.Combine(fullPath, segment);
            if ((File.Exists(fullPath) || Directory.Exists(fullPath)) && IsReparsePoint(fullPath, cfg))
            {
                return L153VerificationResult.Fail(L153ErrorCodes.ReparsePointDenied, "路径段存在重解析点：" + relPath);
            }
        }
        return L153VerificationResult.Pass();
    }

    private static bool IsSafeRelativePath(string relPath)
    {
        if (string.IsNullOrEmpty(relPath) || relPath.IndexOf('\\') >= 0 || relPath.IndexOf(':') >= 0) { return false; }
        if (relPath.StartsWith("/", StringComparison.Ordinal) || relPath.EndsWith("/", StringComparison.Ordinal)) { return false; }
        foreach (string seg in relPath.Split('/'))
        {
            if (string.IsNullOrEmpty(seg) || seg == "." || seg == "..") { return false; }
        }
        return true;
    }

    private static bool IsReparsePoint(string path, L153TrustConfig cfg)
    {
        Func<string, FileAttributes> reader = cfg.AttributeReader ?? File.GetAttributes;
        return (reader(path) & FileAttributes.ReparsePoint) != 0;
    }

    private static string MakeRelativePosixPath(string rootFolder, string fullPath)
    {
        string prefix = rootFolder.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar) + Path.DirectorySeparatorChar;
        return fullPath.Substring(prefix.Length).Replace('\\', '/');
    }

    private static bool TryDecodeBase64(string text, out byte[] bytes)
    {
        try { bytes = Convert.FromBase64String(text); return bytes.Length > 0; }
        catch (FormatException) { bytes = null; return false; }
    }

    private static bool TryParseEcoManifest(string json, out Dictionary<string, string> declared, out string error)
    {
        declared = new Dictionary<string, string>(StringComparer.Ordinal);
        error = string.Empty;
        Match arr = Regex.Match(json, "\"files\"\\s*:\\s*\\[", RegexOptions.CultureInvariant);
        if (!arr.Success) { error = "eco_vram.manifest.json 缺少 files 数组。"; return false; }
        int cursor = arr.Index + arr.Length;
        while (cursor < json.Length)
        {
            while (cursor < json.Length && char.IsWhiteSpace(json[cursor])) { cursor++; }
            if (cursor < json.Length && json[cursor] == ']') { return true; }
            string objText;
            if (!TryReadJsonObject(json, ref cursor, out objText)) { error = "eco_vram.manifest.json files 数组格式无效。"; return false; }
            string relPath, sha256;
            if (!TryExtractJsonString(objText, "path", out relPath) || !TryExtractJsonString(objText, "eco_sha256", out sha256) ||
                !Sha256Hex.IsMatch(sha256) || !IsSafeRelativePath(relPath) || declared.ContainsKey(relPath))
            {
                error = "eco_vram.manifest.json 条目缺少有效 path 或 eco_sha256。";
                return false;
            }
            declared.Add(relPath, sha256);
            while (cursor < json.Length && char.IsWhiteSpace(json[cursor])) { cursor++; }
            if (cursor < json.Length && json[cursor] == ',') { cursor++; }
        }
        error = "eco_vram.manifest.json files 数组未闭合。";
        return false;
    }

    private static bool TryReadJsonObject(string json, ref int cursor, out string objText)
    {
        objText = string.Empty;
        if (cursor >= json.Length || json[cursor] != '{') { return false; }
        int start = cursor, depth = 0;
        bool inString = false, escaped = false;
        while (cursor < json.Length)
        {
            char ch = json[cursor++];
            if (inString)
            {
                if (escaped) { escaped = false; }
                else if (ch == '\\') { escaped = true; }
                else if (ch == '"') { inString = false; }
                continue;
            }
            if (ch == '"') { inString = true; }
            else if (ch == '{') { depth++; }
            else if (ch == '}' && --depth == 0) { objText = json.Substring(start, cursor - start); return true; }
        }
        return false;
    }

    private static bool TryExtractJsonString(string objText, string key, out string value)
    {
        value = string.Empty;
        Match m = Regex.Match(objText, "\"" + Regex.Escape(key) + "\"\\s*:\\s*\"((?:[^\"\\\\]|\\\\.)*)\"", RegexOptions.CultureInvariant);
        if (!m.Success) { return false; }
        value = Regex.Unescape(m.Groups[1].Value);
        return true;
    }
}
}
