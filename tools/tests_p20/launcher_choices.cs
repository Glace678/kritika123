// 【模块职责】用临时玩家设置验证热键保存、原生参数隔离和插拔电后的前台调度。
// 【上游入口与下游输出】与真实启动器源码一同编译，调用正式持久化与应用接口，返回检查结论。
// 【线程模型与不变量】只操作新建空目录和内存 XML，无 GUI、系统注册表、游戏进程或真实存档。
// 【安全修改指南】这是逻辑门禁；Win11 键盘焦点、实际 QoS 和真实电池仍须另测。
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Xml;

namespace KritikaOfflineLauncher
{
public static class P20LauncherChoicesRegression
{
    private static void Need(bool value, string message)
    {
        if (!value)
        {
            throw new InvalidOperationException(message);
        }
    }

    // Optional live WinForms regression; the ordinary Run below still opens no windows.
    public static void VerifyRetiredShortcut(System.Windows.Forms.ToolStripMenuItem shortcut, string root)
    {
        Need(!shortcut.Enabled, "the retired target still accepts menu changes");
        Need(!shortcut.Checked, "the retired target still claims the session shortcut");
        Need(PlayerVideoChoices.ShortcutEnabled(PlayerVideoChoices.Read(root)),
             "ending a game changed the next launch preference");
    }

    public static string Run(string root)
    {
        if (Directory.Exists(root))
        {
            throw new IOException("test output must be new");
        }
        Directory.CreateDirectory(root);
        var choices = PlayerVideoChoices.Read(root);
        Need(PlayerVideoChoices.ShortcutEnabled(choices), "absent preference should default on");
        Need(Directory.GetFiles(root).Length == 0, "reading a default must not write");
        var native = new XmlDocument();
        native.LoadXml("<Option><Preserved type='wstring' value='fixture'/></Option>");
        string before = native.OuterXml;
        choices[PlayerVideoChoices.ShortcutKey] = "0";
        PlayerVideoChoices.Write(root, choices);
        Need(!PlayerVideoChoices.ShortcutEnabled(PlayerVideoChoices.Read(root)), "off failed to persist");
        Need(!PlayerVideoChoices.Apply(root, native.DocumentElement) && native.OuterXml == before,
             "launcher-only value was written into native game XML");
        choices["ForegroundMaxFrameRate"] = "60";
        choices[PlayerVideoChoices.ShortcutKey] = "1";
        PlayerVideoChoices.Write(root, choices);
        Need(PlayerVideoChoices.ShortcutEnabled(PlayerVideoChoices.Read(root)), "on failed to persist");
        Need(PlayerVideoChoices.Apply(root, native.DocumentElement), "actual native selection not applied");
        Need(native.SelectSingleNode("/Option/ForegroundMaxFrameRate/@value").Value == "60"
             && native.SelectSingleNode("/Option/ForegroundSettingsHotkey") == null
             && native.SelectSingleNode("/Option/Preserved/@value").Value == "fixture", "native values changed");
        Need(!PlayerVideoChoices.Apply(root, native.DocumentElement), "unchanged settings rewrote DOM");
        Need(Directory.GetFiles(root).Length == 1, "temp/backup retained");
        OptionalFiles(root);
        Power();
        FrameTails();
        ManifestVerifierGate(root);
        return "LAUNCHER_CHOICES_OK: default-read=0 writes, off/on persisted, "
            + "game XML isolated, AC/thermal policy OK, L153 manifest gate OK";
    }

    public static string RunL153Gate(string root)
    {
        if (!Directory.Exists(root))
        {
            Directory.CreateDirectory(root);
        }
        ManifestVerifierGate(root);
        return "L153_MANIFEST_GATE_OK";
    }

    private static void OptionalFiles(string root)
    {
        string isolated = Path.Combine(root, "optional-file-types");
        Directory.CreateDirectory(isolated);
        string userFile = Path.Combine(isolated, "launcher-player-video.xml");
        Directory.CreateDirectory(userFile);
        bool playerRefused = RefusedExistingDirectory(() => PlayerVideoChoices.Read(isolated));
        string profile = PicturePreset.All[0].Name + ".xml";
        string localPreset = Path.Combine(isolated, "profiles", "p9", profile);
        Directory.CreateDirectory(localPreset);
        bool presetRefused = RefusedExistingDirectory(() => PicturePreset.All[0].Read(isolated));
        Need(playerRefused && presetRefused,
             "existing directory was treated as absent: player=" + playerRefused + ", preset=" + presetRefused);
        Need(Directory.Exists(userFile) && Directory.Exists(localPreset), "read replaced an existing path");
    }

    private static bool RefusedExistingDirectory(Action read)
    {
        try
        {
            read();
            return false;
        }
        catch (UnauthorizedAccessException)
        {
            return true;
        }
        catch (FileNotFoundException)
        {
            // A missing embedded fallback is not a refusal of the existing local directory.
            return false;
        }
    }

    private static void FrameTails()
    {
        var tail = new FrameTimeTail();
        int length = 40001;
        var all = new double[length];
        for (int index = 0; index < length; index++)
        {
            double ms = 1.0 + ((long)index * 1907 % 251) * .125;
            all[index] = ms;
            tail.Add(ms);
        }
        Need(tail.Count == length && tail.Retained == 10000, "frame retention is bounded");
        Array.Sort(all);
        tail.SortRetained();
        foreach (double fraction in new double[] { .01, .001 })
        {
            int needed = (int)Math.Ceiling(fraction * length);
            double sum = 0;
            for (int offset = 0; offset < needed; offset++)
            {
                sum += all[length - 1 - offset];
            }
            Need(tail.SlowFraction(fraction) == 1000 * needed / sum, "exact descending slow tail");
        }
    }

    private static void Power()
    {
        bool battery = false;
        int[] samples = { 1, 0, 255, 1, 255, 0, 1 };
        bool[] expected = { false, true, true, false, false, true, false };
        for (int i = 0; i < samples.Length; i++)
        {
            battery = PacingPower.OnBattery(battery, samples[i]);
            Need(battery == expected[i], "power sample " + i);
        }
        Need(PacingPower.ForegroundPriority(false, 0) == ProcessPriorityClass.High, "cold AC");
        Need(PacingPower.ForegroundPriority(true, 0) == ProcessPriorityClass.AboveNormal, "battery");
        Need(PacingPower.ForegroundPriority(false, 2) == ProcessPriorityClass.AboveNormal, "hot AC");
    }

    private static RSACryptoServiceProvider CreateTestRsa()
    {
        if (Environment.OSVersion.Platform == PlatformID.Win32NT)
        {
            return new RSACryptoServiceProvider(2048, new CspParameters(24));
        }
        return new RSACryptoServiceProvider(2048);
    }

    private static void WriteSig(RSACryptoServiceProvider rsa, string filePath)
    {
        using (SHA256Managed sha = new SHA256Managed())
        {
            byte[] sig = rsa.SignData(File.ReadAllBytes(filePath), sha);
            File.WriteAllText(filePath + ".sig", Convert.ToBase64String(sig), Encoding.ASCII);
        }
    }

    private static void ManifestVerifierGate(string root)
    {
        string gateRoot = Path.Combine(root, "l153-gate");
        Directory.CreateDirectory(gateRoot);
        using (RSACryptoServiceProvider rsa = CreateTestRsa())
        {
            L153TrustConfig cfg = new L153TrustConfig();
            cfg.RsaPublicKeyXml = rsa.ToXmlString(false);
            cfg.ResourceAssembly = null;
            TestEcoVramGate(Path.Combine(gateRoot, "eco"), rsa, cfg);
            TestFastOverlayGate(Path.Combine(gateRoot, "fast"), rsa, cfg);
            TestProfileAndReparseGate(Path.Combine(gateRoot, "profiles-case"), cfg);
        }
    }

    private static void TestEcoVramGate(string workRoot, RSACryptoServiceProvider rsa, L153TrustConfig cfg)
    {
        string ecoDir = Path.Combine(workRoot, "fast_overlay_eco_vram");
        string texDir = Path.Combine(ecoDir, "Textures");
        Directory.CreateDirectory(texDir);
        string ddsPath = Path.Combine(texDir, "hero.dds");
        byte[] ddsBytes = new byte[] { 0x44, 0x44, 0x53, 0x20, 0x7C, 0x00, 0x00, 0x00 };
        File.WriteAllBytes(ddsPath, ddsBytes);
        string ddsHash = L153ManifestVerifier.ComputeFileSha256(ddsPath);
        string manifestPath = Path.Combine(ecoDir, "eco_vram.manifest.json");
        string manifestJson = "{\"schema\":\"kritika.eco_vram_overlay.v1\",\"files\":[{\"path\":\"Textures/hero.dds\",\"eco_sha256\":\"" + ddsHash + "\"}]}\n";
        File.WriteAllText(manifestPath, manifestJson, new UTF8Encoding(false));
        Need(L153ManifestVerifier.VerifyEcoVramOverlay(workRoot, cfg).ErrorCode == L153ErrorCodes.ManifestSigInvalid,
             "unsigned eco manifest must fail");
        WriteSig(rsa, manifestPath);
        Need(L153ManifestVerifier.VerifyEcoVramOverlay(workRoot, cfg).Ok, "signed eco overlay must pass");
        ddsBytes[7] ^= 0xFF;
        File.WriteAllBytes(ddsPath, ddsBytes);
        Need(L153ManifestVerifier.VerifyEcoVramOverlay(workRoot, cfg).ErrorCode == L153ErrorCodes.EcoOverlayHashMismatch,
             "tampered DDS must fail with L153_ECO_OVERLAY_HASH_MISMATCH");
        ddsBytes[7] ^= 0xFF;
        File.WriteAllBytes(ddsPath, ddsBytes);
        string extraPath = Path.Combine(ecoDir, "undeclared.dds");
        File.WriteAllBytes(extraPath, ddsBytes);
        Need(L153ManifestVerifier.VerifyEcoVramOverlay(workRoot, cfg).ErrorCode == L153ErrorCodes.EcoOverlayHashMismatch,
             "undeclared extra file in eco overlay must fail");
        File.Delete(extraPath);
        string badPathJson = "{\"files\":[{\"path\":\"../escape.dds\",\"eco_sha256\":\"" + ddsHash + "\"}]}";
        File.WriteAllText(manifestPath, badPathJson, new UTF8Encoding(false));
        WriteSig(rsa, manifestPath);
        Need(L153ManifestVerifier.VerifyEcoVramOverlay(workRoot, cfg).ErrorCode == L153ErrorCodes.EcoOverlayHashMismatch,
             "parent path traversal must fail");
    }

    private static void TestFastOverlayGate(string workRoot, RSACryptoServiceProvider rsa, L153TrustConfig cfg)
    {
        string fastDir = Path.Combine(workRoot, "fast_overlay_p4");
        Directory.CreateDirectory(fastDir);
        string xmlPath = Path.Combine(fastDir, "DefaultHigh.xml");
        File.WriteAllText(xmlPath, "<allm><Option /></allm>", new UTF8Encoding(false));
        string xmlHash = L153ManifestVerifier.ComputeFileSha256(xmlPath);
        string listPath = Path.Combine(fastDir, "fast_overlay.files.sha256");
        File.WriteAllText(listPath, xmlHash + "  DefaultHigh.xml\n", Encoding.ASCII);
        string metaPath = Path.Combine(fastDir, "fast_overlay.manifest.json");
        File.WriteAllText(metaPath, "{\"schema\":1}\n", new UTF8Encoding(false));
        Need(L153ManifestVerifier.VerifyFastOverlay(workRoot, true, cfg).ErrorCode == L153ErrorCodes.ManifestSigInvalid,
             "unsigned fast_overlay.files.sha256 must fail");
        WriteSig(rsa, listPath);
        WriteSig(rsa, metaPath);
        Need(L153ManifestVerifier.VerifyFastOverlay(workRoot, true, cfg).Ok, "signed fast overlay + manifest.json must pass");
        File.WriteAllText(metaPath, "{\"schema\":999}\n", new UTF8Encoding(false));
        Need(L153ManifestVerifier.VerifyFastOverlay(workRoot, true, cfg).ErrorCode == L153ErrorCodes.ManifestSigInvalid,
             "tampered fast_overlay.manifest.json must not be exempted");
        WriteSig(rsa, metaPath);
        File.WriteAllText(xmlPath, "<allm><Option tampered=\"1\"/></allm>", new UTF8Encoding(false));
        string forgedHash = L153ManifestVerifier.ComputeFileSha256(xmlPath);
        File.Delete(listPath + ".sig");
        File.WriteAllText(listPath, forgedHash + "  DefaultHigh.xml\n", Encoding.ASCII);
        Need(L153ManifestVerifier.VerifyFastOverlay(workRoot, true, cfg).ErrorCode == L153ErrorCodes.ManifestSigInvalid,
             "simultaneously tampered file and unsigned list must fail");
        L153TrustConfig pinnedCfg = new L153TrustConfig();
        pinnedCfg.RsaPublicKeyXml = cfg.RsaPublicKeyXml;
        pinnedCfg.PinnedManifestHashes.Add(L153ManifestVerifier.ComputeFileSha256(listPath));
        Need(L153ManifestVerifier.VerifyFastOverlay(workRoot, true, pinnedCfg).Ok, "pinned root hash mode must pass");
    }

    private static void TestProfileAndReparseGate(string workRoot, L153TrustConfig cfg)
    {
        string profilesDir = Path.Combine(workRoot, "profiles");
        string p9Dir = Path.Combine(profilesDir, "p9");
        Directory.CreateDirectory(p9Dir);
        string injectedRoot = Path.Combine(profilesDir, "desktop-high-144hz.xml");
        File.WriteAllText(injectedRoot, "<KritikaProfile name=\"desktop-high-144hz\"><Option><Shadow value=\"999\"/></Option></KritikaProfile>", new UTF8Encoding(false));
        Need(L153ManifestVerifier.VerifyLocalProfiles(workRoot, cfg).ErrorCode == L153ErrorCodes.ProfileTampered,
             "tampered local profiles/desktop-high-144hz.xml must fail with L153_PROFILE_TAMPERED");
        File.Delete(injectedRoot);
        string validP9 = Path.Combine(p9Dir, "desktop-high-144hz.xml");
        string dummyXml = "<KritikaProfile name=\"desktop-high-144hz\" warmupMiB=\"512\"/>";
        File.WriteAllText(validP9, dummyXml, new UTF8Encoding(false));
        L153TrustConfig pinnedProfileCfg = new L153TrustConfig();
        pinnedProfileCfg.ResourceAssembly = null;
        pinnedProfileCfg.PinnedProfileHashes["p9/desktop-high-144hz.xml"] = L153ManifestVerifier.ComputeFileSha256(validP9);
        Need(L153ManifestVerifier.VerifyLocalProfiles(workRoot, pinnedProfileCfg).Ok, "matching pinned profile must pass");
        pinnedProfileCfg.AttributeReader = delegate(string p)
        {
            return string.Equals(p, validP9, StringComparison.OrdinalIgnoreCase)
                ? (FileAttributes.Normal | FileAttributes.ReparsePoint)
                : File.GetAttributes(p);
        };
        Need(L153ManifestVerifier.VerifyLocalProfiles(workRoot, pinnedProfileCfg).ErrorCode == L153ErrorCodes.ReparsePointDenied,
             "reparse point on local profile must be blocked");
    }
}
}
