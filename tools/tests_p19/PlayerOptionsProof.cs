// 【职责】从真正编译的启动器读取玩家设置逻辑，验证画面与原生五路音量的落盘行为。
// 【入口】测试程序参数依次是启动器、空临时目录、含三个原始预设的工作副本目录。
// 【不变量】预设只从磁盘读；每轮在独立内存树里检查读写，不动玩家的原配置。
// 【复核】同时检查重复执行、缺失或类型不同的可选声音树，以及未知项原样保留。
using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Xml;

internal sealed class PlayerOptionsProof
{
    private readonly Assembly launcherAssembly;
    private readonly MethodInfo write, apply;
    private readonly string root;
    private readonly string[] names = { "MasterVolume", "EffectVolume", "StreamVolume", "UiVolume", "AmbienceVolume" };

    private PlayerOptionsProof(string launcher, string directory)
    {
        root = directory;
        launcherAssembly = Assembly.LoadFrom(launcher);
        var owner = launcherAssembly.GetType("KritikaOfflineLauncher.PlayerVideoChoices", true);
        var flags = BindingFlags.NonPublic | BindingFlags.Static;
        write = owner.GetMethod("Write", flags);
        apply = owner.GetMethod("Apply", flags);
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
        Console.WriteLine("PASS registered four/five volume channels in all three presets, repeat, unknown, absent, ambiguous, clean baseline and CLI order");
    }
}
