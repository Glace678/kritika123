// 【职责】从真正编译的启动器读取玩家设置逻辑，验证画面、五路音量及 16 组极端对抗边界。
// 【入口】测试程序参数依次是启动器、空临时目录、含三个原始预设的工作副本目录，可选原版预设根目录。
// 【不变量】预设只从磁盘读；每组对抗用例在独立临时子目录运行，不污染合法配置或玩家原文件。
// 【复核】同时检查常规五路、极端分辨率/帧率/模式、损坏与超大/DTD XML、UTF-16LE、只读与编辑锁及 25 字段白名单。
using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Text;
using System.Xml;

internal sealed class PlayerOptionsProof
{
    private const BindingFlags StaticAll = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static;
    private readonly Assembly launcherAssembly;
    private readonly Type choicesType, profileType, programType, flagsType;
    private readonly MethodInfo write, read, saveChanges, apply, validateOption, optionTree, loadOrRecover, repairRes;
    private readonly string root;
    private readonly string[] names = { "MasterVolume", "EffectVolume", "StreamVolume", "UiVolume", "AmbienceVolume" };

    private PlayerOptionsProof(string launcher, string directory)
    {
        root = directory;
        launcherAssembly = Assembly.LoadFrom(launcher);
        choicesType = launcherAssembly.GetType("KritikaOfflineLauncher.PlayerVideoChoices", true);
        profileType = launcherAssembly.GetType("KritikaOfflineLauncher.ProfileSettings", true);
        programType = launcherAssembly.GetType("KritikaOfflineLauncher.Program", true);
        flagsType = launcherAssembly.GetType("KritikaOfflineLauncher.LaunchOptions", true);
        write = choicesType.GetMethod("Write", StaticAll);
        read = choicesType.GetMethod("Read", StaticAll);
        saveChanges = choicesType.GetMethod("SaveChanges", StaticAll);
        apply = choicesType.GetMethod("Apply", StaticAll);
        validateOption = profileType.GetMethod("ValidateOption", StaticAll);
        optionTree = programType.GetMethod("OptionTree", StaticAll);
        loadOrRecover = programType.GetMethod("LoadOrRecoverOptionXml", StaticAll);
        repairRes = programType.GetMethod("RepairOptionResolution", StaticAll);
    }

    private bool Apply(XmlElement option)
    {
        return (bool)apply.Invoke(null, new object[] { root, option });
    }

    private static void Need(bool result, string detail)
    {
        if (!result)
        {
            throw new InvalidOperationException(detail);
        }
    }

    private void Profiles(string directory)
    {
        var values = new Dictionary<string, string>();
        foreach (string name in names)
        {
            values[name] = "0.5";
        }
        values["ForegroundMaxFrameRate"] = "144";
        write.Invoke(null, new object[] { root, values });
        foreach (string profile in new string[] { "DefaultLow.xml", "DefaultMedium.xml", "DefaultHigh.xml" })
        {
            var doc = new XmlDocument();
            doc.Load(Path.Combine(directory, profile));
            var option = doc.DocumentElement["Option"];
            string other = option["Audio"]["dopplerfactor"].OuterXml;
            XmlElement volume = option["Audio"]["volume"];
            bool hasAmbience = volume["AmbienceVolume"] != null;
            Need(Apply(option) && !Apply(option), "first application or repeat: " + profile);
            foreach (string name in names)
            {
                if (name == "AmbienceVolume" && !hasAmbience)
                {
                    Need(volume[name] == null, "unregistered stock ambience was created");
                    continue;
                }
                Need(volume[name] != null && volume[name].GetAttribute("value") == "0.5", name);
            }
            Need(option["Audio"]["dopplerfactor"].OuterXml == other, "unrelated audio property");
            Need(option["ForegroundMaxFrameRate"].GetAttribute("value") == "144", "foreground FPS");
        }
    }

    private void PicturePresets(string originalRoot)
    {
        const BindingFlags flags = BindingFlags.NonPublic | BindingFlags.Static | BindingFlags.Instance;
        Type picture = launcherAssembly.GetType("KritikaOfflineLauncher.PicturePreset", true);
        var presets = (Array)picture.GetField("All", flags).GetValue(null);
        Need(presets.Length == 4, "picture preset count");
        var unique = new HashSet<string>();
        foreach (object preset in presets)
        {
            string name = (string)picture.GetField("Name", flags).GetValue(preset);
            var read = picture.GetMethod("Read", flags);
            var installed = (Dictionary<string, string>)read.Invoke(preset, new object[] { originalRoot });
            var portable = (Dictionary<string, string>)read.Invoke(preset, new object[] { root });
            var original = new XmlDocument();
            original.Load(Path.Combine(originalRoot, "profiles", "p9", name + ".xml"));
            var controls = new SortedDictionary<string, string>();
            foreach (XmlElement field in original.SelectNodes("/KritikaProfile/Option/*"))
            {
                if (field.Name == "RefreshRateLock" || field.Name.EndsWith("FrameRate"))
                {
                    continue;
                }
                string expected = field.GetAttribute("value");
                Need(installed[field.Name] == expected && portable[field.Name] == expected, name + field.Name);
                controls.Add(field.Name, expected);
            }
            Need(installed.Count == 16 && portable.Count == controls.Count, "graphics-only fields");
            unique.Add(string.Join(";", new List<string>(controls.Values).ToArray()));
            portable.Add("ForegroundMaxFrameRate", "165");
            write.Invoke(null, new object[] { root, portable });
            var stock = new XmlDocument();
            stock.LoadXml("<Option><Custom type='uint32' value='17'/></Option>");
            Need(Apply(stock.DocumentElement) && !Apply(stock.DocumentElement), "normal XML apply/repeat");
            foreach (var pair in controls)
            {
                var expected = original.SelectSingleNode("/KritikaProfile/Option/" + pair.Key) as XmlElement;
                Need(stock.DocumentElement[pair.Key].OuterXml == expected.OuterXml, "typed option: " + pair.Key);
            }
            Need(stock.DocumentElement["Custom"].GetAttribute("value") == "17", "unrelated data preserved");
            Need(stock.DocumentElement["ForegroundMaxFrameRate"].GetAttribute("value") == "165", "frame cap");
        }
        Need(unique.Count == 4, "presets must actually differ");
    }

    private void MissingVolume()
    {
        write.Invoke(null, new object[] { root, new Dictionary<string, string> { { "MasterVolume", "0" } } });
        string volume = "<MasterVolume type='float' value='1'/>";
        string typed = "<Audio type='AudioOption'><volume type='VolumeInfo'>" + volume + "</volume></Audio>";
        foreach (string xml in new string[] { "", typed + typed, typed.Replace("type='float'", "type='wstring'"),
                                               typed.Replace(volume, volume + volume) })
        {
            var doc = new XmlDocument();
            doc.LoadXml("<Option>" + xml + "</Option>");
            string before = doc.OuterXml;
            Need(!Apply(doc.DocumentElement) && before == doc.OuterXml, "unknown sound schema was written");
        }
    }

    private void BaselineAndCommandLine(string directory)
    {
        var choices = new Dictionary<string, string> { { "MasterVolume", "0" }, { "ForegroundMaxFrameRate", "165" } };
        write.Invoke(null, new object[] { root, choices });
        var flagsType = launcherAssembly.GetType("KritikaOfflineLauncher.LaunchOptions", true);
        var profileType = launcherAssembly.GetType("KritikaOfflineLauncher.ProfileSettings", true);
        var flags = Activator.CreateInstance(flagsType, true);
        var profile = Activator.CreateInstance(profileType, true);
        var method = profileType.GetMethod("ApplyOption");
        var doc = new XmlDocument();
        doc.Load(Path.Combine(directory, "DefaultLow.xml"));
        var option = doc.DocumentElement["Option"];
        string before = option.OuterXml;
        flagsType.GetField("Profile").SetValue(flags, "baseline");
        Need(!(bool)method.Invoke(profile, new object[] { option, flags, null, root })
             && before == option.OuterXml, "baseline changed by saved preferences");
        flagsType.GetField("Profile").SetValue(flags, "existing");
        flagsType.GetField("Fps").SetValue(flags, "120");
        Need((bool)method.Invoke(profile, new object[] { option, flags, null, root }), "explicit change absent");
        Need(option["ForegroundMaxFrameRate"].GetAttribute("value") == "120", "command line lost precedence");
        Need(option["Audio"]["volume"]["MasterVolume"].GetAttribute("value") == "0", "saved volume lost");
    }

    private void FuturePreferenceFields()
    {
        const BindingFlags flags = BindingFlags.NonPublic | BindingFlags.Static;
        var owner = launcherAssembly.GetType("KritikaOfflineLauncher.PlayerVideoChoices", true);
        var save = owner.GetMethod("SaveChanges", flags);
        string path = Path.Combine(root, "launcher-player-video.xml");
        var doc = new XmlDocument();
        doc.LoadXml("<PlayerVideo FutureLayout='preserve' ForegroundMaxFrameRate='60'>"
                    + "<Later id='future'><Leaf>unchanged</Leaf></Later></PlayerVideo>");
        doc.Save(path);
        var opened = new Dictionary<string, string> { { "ForegroundMaxFrameRate", "60" } };
        var changed = new Dictionary<string, string> { { "ForegroundMaxFrameRate", "120" } };
        save.Invoke(null, new object[] { root, opened, changed });
        doc.Load(path);
        Need(doc.DocumentElement.GetAttribute("ForegroundMaxFrameRate") == "120", "known edit not saved");
        Need(doc.DocumentElement.GetAttribute("FutureLayout") == "preserve", "lost future scalar preference");
        Need(doc.DocumentElement["Later"] != null &&
             doc.DocumentElement["Later"].GetAttribute("id") == "future" &&
             doc.DocumentElement["Later"]["Leaf"].InnerText == "unchanged", "lost future preference subtree");
        save.Invoke(null, new object[] { root, changed, new Dictionary<string, string>() });
        doc.Load(path);
        Need(!doc.DocumentElement.HasAttribute("ForegroundMaxFrameRate") &&
             doc.DocumentElement.GetAttribute("FutureLayout") == "preserve" &&
             doc.DocumentElement["Later"] != null, "reset removed unrelated options");
    }

    private string IsolatedDir(string tag)
    {
        string dir = Path.Combine(root, "adv-" + tag);
        Directory.CreateDirectory(dir);
        return dir;
    }

    private static string PrefsPath(string dir) { return Path.Combine(dir, "launcher-player-video.xml"); }
    private static void WriteUtf8(string path, string text) { File.WriteAllText(path, text, new UTF8Encoding(false)); }
    private static Dictionary<string, string> Pair(string k, string v) { return new Dictionary<string, string> { { k, v } }; }
    private static XmlElement XmlElem(string xml)
    {
        var doc = new XmlDocument();
        doc.LoadXml(xml);
        return doc.DocumentElement;
    }

    private byte[] SeedValid(string dir)
    {
        write.Invoke(null, new object[] { dir, new Dictionary<string, string> { { "ForegroundMaxFrameRate", "60" }, { "TextureSize", "1" } } });
        return File.ReadAllBytes(PrefsPath(dir));
    }

    private static void AssertSameBytes(byte[] expected, byte[] actual, string detail)
    {
        Need(expected.Length == actual.Length, detail);
        for (int i = 0; i < expected.Length; i++) { Need(expected[i] == actual[i], detail); }
    }

    private static void ExpectInner(Action action, Type expectedType, string detail)
    {
        try { action(); }
        catch (TargetInvocationException ex)
        {
            Need(ex.InnerException != null && expectedType.IsInstanceOfType(ex.InnerException), detail);
            return;
        }
        throw new InvalidOperationException("expected exception not thrown: " + detail);
    }

    private void ExpectRead(string dir, Type exType, string detail) { ExpectInner(() => read.Invoke(null, new object[] { dir }), exType, detail); }
    private void ExpectValidate(string xml, string detail) { ExpectInner(() => validateOption.Invoke(null, new object[] { XmlElem(xml) }), typeof(FormatException), detail); }
    private void ExpectWrite(string dir, Dictionary<string, string> map, string detail) { ExpectInner(() => write.Invoke(null, new object[] { dir, map }), typeof(ArgumentException), detail); }

    private void AssertResRejected(string resVal, string modeVal, string modeType, string detail)
    {
        var opt = XmlElem("<Option><Resolution type='int2' value='" + resVal + "'/><ScreenMode type='" + modeType + "' value='" + modeVal + "'/></Option>");
        try
        {
            bool changed = (bool)repairRes.Invoke(null, new object[] { opt, Activator.CreateInstance(flagsType, true), 1920, 1080, 1920, 1040 });
            Need(changed && opt["ScreenMode"].GetAttribute("value") == "0", "bad display not repaired: " + detail);
            Need(opt["Resolution"].GetAttribute("value") != resVal || modeVal != "0", detail);
        }
        catch (TargetInvocationException ex) { Need(ex.InnerException is InvalidOperationException, "unexpected repair error: " + detail); }
    }

    private void AssertRecoverFromBackup(string dir, string badOptionXml, string detail)
    {
        string optPath = Path.Combine(dir, "option.xml");
        WriteUtf8(optPath, badOptionXml);
        WriteUtf8(Path.Combine(dir, "option.sm1.bak"), "<allm version='(0,0)'><Option type='Option'/></allm>");
        object[] callArgs = new object[] { optPath, false };
        var recovered = (XmlDocument)loadOrRecover.Invoke(null, callArgs);
        Need((bool)callArgs[1] && recovered.DocumentElement.Name == "allm", detail + ": recovery failed");
        Need(Directory.GetFiles(dir, "option.xml.invalid-*.bak").Length == 1, detail + ": backup missing");
    }

    private void ExtremeResZeroAndBelowMin()
    {
        string dir = IsolatedDir("01-res-min");
        byte[] before = SeedValid(dir);
        AssertResRejected("(0, 0 )", "0", "uint32", "0x0 resolution");
        AssertResRejected("(639, 479 )", "0", "uint32", "639x479 below 640x480");
        AssertSameBytes(before, File.ReadAllBytes(PrefsPath(dir)), "disk mutated");
    }

    private void ExtremeResOver8KAndIntMax()
    {
        string dir = IsolatedDir("02-res-max");
        byte[] before = SeedValid(dir);
        string maxVal = int.MaxValue.ToString();
        AssertResRejected("(15360, 8640 )", "1", "uint32", "over-8K resolution");
        AssertResRejected("(" + maxVal + ", " + maxVal + " )", "1", "uint32", "int.MaxValue resolution");
        AssertResRejected("(9999999999, 9999999999 )", "0", "uint32", "int32 overflow resolution");
        AssertSameBytes(before, File.ReadAllBytes(PrefsPath(dir)), "disk mutated");
    }

    private void ExtremeFrameRateBounds()
    {
        string dir = IsolatedDir("03-fps-bounds");
        byte[] before = SeedValid(dir);
        foreach (string bad in new string[] { "-1", "0", "19", "361" })
        {
            ExpectValidate("<Option><ForegroundMaxFrameRate type='float' value='" + bad + "'/></Option>", "fg " + bad);
            ExpectWrite(dir, Pair("ForegroundMaxFrameRate", bad), "w " + bad);
        }
        foreach (string badBg in new string[] { "-1", "0", "9", "61" }) { ExpectValidate("<Option><BackgroundMaxFrameRate type='float' value='" + badBg + "'/></Option>", "bg " + badBg); }
        AssertSameBytes(before, File.ReadAllBytes(PrefsPath(dir)), "disk mutated");
    }

    private void ExtremeInvalidScreenMode()
    {
        string dir = IsolatedDir("04-screen-mode");
        byte[] before = SeedValid(dir);
        AssertResRejected("(640, 480 )", "-1", "uint32", "ScreenMode -1");
        AssertResRejected("(640, 480 )", "3", "uint32", "ScreenMode 3");
        AssertResRejected("(640, 480 )", "1", "int32", "ScreenMode wrong type");
        AssertSameBytes(before, File.ReadAllBytes(PrefsPath(dir)), "disk mutated");
    }

    private void CorruptedTruncatedXml()
    {
        string dir = IsolatedDir("05-truncated");
        WriteUtf8(PrefsPath(dir), "<PlayerVideo ForegroundMaxFrameRate='60'");
        ExpectRead(dir, typeof(XmlException), "truncated prefs");
        string optPath = Path.Combine(dir, "option.xml");
        WriteUtf8(optPath, "<allm><Option><Broken");
        ExpectInner(() => loadOrRecover.Invoke(null, new object[] { optPath, false }), typeof(IOException), "no bak");
        AssertRecoverFromBackup(dir, "<allm><Option><Broken", "truncated option");
    }

    private void CorruptedWrongRootElement()
    {
        string dir = IsolatedDir("06-wrong-root");
        WriteUtf8(PrefsPath(dir), "<NotPlayerVideo ForegroundMaxFrameRate='60'/>");
        ExpectRead(dir, typeof(FormatException), "wrong prefs root");
        AssertRecoverFromBackup(dir, "<WrongRoot><Option/></WrongRoot>", "wrong option root");
    }

    private void OversizedXmlOver64KiB()
    {
        string dir = IsolatedDir("07-oversized");
        WriteUtf8(PrefsPath(dir), "<PlayerVideo Pad='" + new string('A', 66000) + "'/>");
        ExpectRead(dir, typeof(FormatException), "over 65536 bytes");
    }

    private void DtdEntityInjectionXml()
    {
        string dir = IsolatedDir("08-dtd-xxe");
        WriteUtf8(PrefsPath(dir), "<!DOCTYPE PlayerVideo [<!ENTITY xxe '60'>]><PlayerVideo ForegroundMaxFrameRate='&xxe;'/>");
        ExpectRead(dir, typeof(XmlException), "DTD must be prohibited");
    }

    private void UnknownPresetEnumAndOverlongString()
    {
        string dir = IsolatedDir("09-enum-overlong");
        byte[] before = SeedValid(dir);
        string longVal = new string('9', 4096);
        ExpectWrite(dir, Pair("TextureSize", "99"), "enum");
        ExpectWrite(dir, Pair("ForegroundMaxFrameRate", longVal), "long");
        AssertSameBytes(before, File.ReadAllBytes(PrefsPath(dir)), "disk mutated");
        WriteUtf8(PrefsPath(dir), "<PlayerVideo BloomQuality='" + longVal + "'/>");
        ExpectRead(dir, typeof(FormatException), "read overlong enum");
    }

    private void EncodingUtf8NoBomToUtf16Le()
    {
        string dir = IsolatedDir("10-utf8-nobom");
        string prefs = PrefsPath(dir);
        WriteUtf8(prefs, "<PlayerVideo ForegroundMaxFrameRate='60' Note='utf8-nobom'/>");
        saveChanges.Invoke(null, new object[] { dir, Pair("ForegroundMaxFrameRate", "60"), Pair("ForegroundMaxFrameRate", "120") });
        byte[] raw = File.ReadAllBytes(prefs);
        Need(raw.Length >= 4 && raw[0] == 0xFF && raw[1] == 0xFE, "saved prefs not UTF-16LE BOM");
        string decoded = new UnicodeEncoding(false, true).GetString(raw, 2, raw.Length - 2);
        Need(decoded.Contains("Note=\"utf8-nobom\"") && decoded.Contains("ForegroundMaxFrameRate=\"120\""), "utf8 lost");
        string optPath = Path.Combine(dir, "option.xml");
        WriteUtf8(optPath, "<allm version='(0,0)'><Option type='Option'/></allm>");
        object[] callArgs = new object[] { optPath, false };
        loadOrRecover.Invoke(null, callArgs);
        Need((bool)callArgs[1], "UTF-8 no-BOM option.xml must trigger forceWrite");
    }

    private void EncodingGbkAndRareZeroWidthChars()
    {
        string dir = IsolatedDir("11-gbk-rare");
        string prefs = PrefsPath(dir);
        string rare = "\uD842\uDFB7\u200B\u200D";
        WriteUtf8(prefs, "<PlayerVideo ForegroundMaxFrameRate='60' Rare='" + rare + "'/>");
        saveChanges.Invoke(null, new object[] { dir, Pair("ForegroundMaxFrameRate", "60"), Pair("ForegroundMaxFrameRate", "90") });
        byte[] raw = File.ReadAllBytes(prefs);
        Need(raw.Length >= 4 && raw[0] == 0xFF && raw[1] == 0xFE, "rare-char prefs not UTF-16LE");
        var checkDoc = new XmlDocument();
        checkDoc.Load(prefs);
        Need(checkDoc.DocumentElement.GetAttribute("Rare") == rare, "rare/zero-width chars drifted");
        byte[] rawGbk = { 0x3C, 0x50, 0x6C, 0x61, 0x79, 0x65, 0x72, 0x56, 0x69, 0x64, 0x65, 0x6F, 0x20, 0x4E, 0x3D, 0x27, 0xB2, 0xE2, 0xCA, 0xD4, 0x27, 0x2F, 0x3E };
        File.WriteAllBytes(prefs, rawGbk);
        ExpectRead(dir, typeof(XmlException), "undeclared raw GBK must fail");
    }

    private void ReadOnlyDirectoryRejection()
    {
        string dir = IsolatedDir("12-readonly");
        byte[] before = SeedValid(dir);
        string prefs = PrefsPath(dir);
        string lockPath = prefs + ".edit-lock";
        File.WriteAllBytes(lockPath, new byte[0]);
        File.SetAttributes(prefs, FileAttributes.ReadOnly);
        File.SetAttributes(lockPath, FileAttributes.ReadOnly);
        File.SetAttributes(dir, File.GetAttributes(dir) | FileAttributes.ReadOnly);
        try
        {
            ExpectInner(() => saveChanges.Invoke(null, new object[] { dir, Pair("ForegroundMaxFrameRate", "60"), Pair("ForegroundMaxFrameRate", "144") }), typeof(UnauthorizedAccessException), "readonly fail");
            AssertSameBytes(before, File.ReadAllBytes(prefs), "readonly write polluted file");
            Need(Directory.GetFiles(dir, ".option-*.tmp").Length == 0, "readonly write left temp file");
        }
        finally
        {
            File.SetAttributes(dir, File.GetAttributes(dir) & ~FileAttributes.ReadOnly);
            File.SetAttributes(prefs, FileAttributes.Normal);
            if (File.Exists(lockPath)) { File.SetAttributes(lockPath, FileAttributes.Normal); }
            if (File.Exists(lockPath)) { File.Delete(lockPath); }
        }
    }

    private void EditLockConcurrentContention()
    {
        string dir = IsolatedDir("13-edit-lock");
        byte[] before = SeedValid(dir);
        string prefs = PrefsPath(dir);
        string lockPath = prefs + ".edit-lock";
        var edited = Pair("ForegroundMaxFrameRate", "144");
        using (new FileStream(lockPath, FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None)) { ExpectInner(() => saveChanges.Invoke(null, new object[] { dir, Pair("ForegroundMaxFrameRate", "60"), edited }), typeof(IOException), "held .edit-lock"); }
        if (File.Exists(lockPath)) { File.Delete(lockPath); }
        AssertSameBytes(before, File.ReadAllBytes(prefs), "locked save mutated file");
        Need(Directory.GetFiles(dir, ".option-*.tmp").Length == 0, "locked save left temp file");
        ExpectInner(() => saveChanges.Invoke(null, new object[] { dir, Pair("ForegroundMaxFrameRate", "30"), edited }), typeof(IOException), "optimistic conflict");
        AssertSameBytes(before, File.ReadAllBytes(prefs), "conflict mutated file");
    }

    private void Whitelist25AndUnapprovedKeyRejection()
    {
        string dir = IsolatedDir("14-whitelist-25");
        Need(((Array)choicesType.GetField("Fields", StaticAll).GetValue(null)).Length == 25, "Fields must have 25 entries");
        ExpectValidate("<Option><UnapprovedKey type='uint32' value='1'/></Option>", "unapproved Option key");
        write.Invoke(null, new object[] { dir, new Dictionary<string, string> { { "ForegroundMaxFrameRate", "60" }, { "UnapprovedKey", "1" } } });
        var saved = new XmlDocument();
        saved.Load(PrefsPath(dir));
        Need(!saved.DocumentElement.HasAttribute("UnapprovedKey"), "unapproved key leaked into prefs XML");
    }

    private void MissingRequiredNodes()
    {
        string dir = IsolatedDir("15-missing-nodes");
        var noOpt = new XmlDocument();
        noOpt.LoadXml("<allm version='(0,0)'/>");
        ExpectInner(() => optionTree.Invoke(null, new object[] { noOpt }), typeof(FormatException), "missing Option");
        string p9Dir = Path.Combine(dir, Path.Combine("profiles", "p9"));
        Directory.CreateDirectory(p9Dir);
        WriteUtf8(Path.Combine(p9Dir, "desktop-mid-120fps.xml"), "<KritikaProfile name='desktop-mid-120fps' warmupMiB='64'><System/></KritikaProfile>");
        var flags = Activator.CreateInstance(flagsType, true);
        flagsType.GetField("Profile").SetValue(flags, "desktop-mid-120fps");
        ExpectInner(() => profileType.GetMethod("Read", StaticAll).Invoke(null, new object[] { dir, flags }), typeof(FormatException), "missing Option in Profile");
        ExpectValidate("<Option><FXAAEnable value='1'/></Option>", "missing type attribute in Option");
    }

    private void MixedValidAndInvalidAttributesContract()
    {
        string dir = IsolatedDir("16-mixed-attrs");
        byte[] before = SeedValid(dir);
        ExpectWrite(dir, new Dictionary<string, string> { { "ForegroundMaxFrameRate", "120" }, { "TextureSize", "2" }, { "BloomQuality", "99" } }, "mixed write");
        AssertSameBytes(before, File.ReadAllBytes(PrefsPath(dir)), "partial write");
        WriteUtf8(PrefsPath(dir), "<PlayerVideo ForegroundMaxFrameRate='120' FutureKeep='ok' MasterVolume='2.5'/>");
        ExpectRead(dir, typeof(FormatException), "mixed read");
        ExpectValidate("<Option><FXAAEnable type='uint32' value='1'/><TextureSize type='uint32' value='9'/></Option>", "mixed Option");
    }

    public static void Main(string[] args)
    {
        var proof = new PlayerOptionsProof(args[0], args[1]);
        proof.Profiles(args[2]);
        if (args.Length == 4)
        {
            proof.PicturePresets(args[3]);
        }
        proof.MissingVolume();
        proof.BaselineAndCommandLine(args[2]);
        proof.FuturePreferenceFields();
        proof.ExtremeResZeroAndBelowMin();
        proof.ExtremeResOver8KAndIntMax();
        proof.ExtremeFrameRateBounds();
        proof.ExtremeInvalidScreenMode();
        proof.CorruptedTruncatedXml();
        proof.CorruptedWrongRootElement();
        proof.OversizedXmlOver64KiB();
        proof.DtdEntityInjectionXml();
        proof.UnknownPresetEnumAndOverlongString();
        proof.EncodingUtf8NoBomToUtf16Le();
        proof.EncodingGbkAndRareZeroWidthChars();
        proof.ReadOnlyDirectoryRejection();
        proof.EditLockConcurrentContention();
        proof.Whitelist25AndUnapprovedKeyRejection();
        proof.MissingRequiredNodes();
        proof.MixedValidAndInvalidAttributesContract();
        Console.WriteLine("PASS 5 baseline + 16 adversarial PlayerOptionsProof checks");
    }
}
