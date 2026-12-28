// 【职责】管理玩家明确选择的原生画面设置，不模拟游戏不支持的开关。
// 【上下游】设置窗写入本机偏好；启动端在应用硬件档后、命令行前写入原 option.xml。
// 【不变量】只读写下面登记的标量；未选择的字段不触碰。游戏运行中不写原文件。
// 【复核】测试下次启动、选项清空、未知字段保留及非法取值拒绝。
using System;
using System.Collections.Generic;
using System.IO;
using System.Xml;

namespace KritikaOfflineLauncher
{
internal sealed class VideoChoice
{
    internal readonly string Key, Label, Type;
    internal readonly string[] Values;
    internal readonly bool IsVolume;
    internal VideoChoice(string key, string label, string type, params string[] values)
        : this(key, label, type, false, values) {}

    private VideoChoice(string key, string label, string type, bool volume, string[] values)
    {
        IsVolume = volume;
        Key = key;
        Label = label;
        Type = type;
        Values = values;
    }

    internal bool IsPicture
    {
        get
        {
            return !IsVolume && Type != "launcher" && Key != "RefreshRateLock" &&
                Key != "ForegroundMaxFrameRate" && Key != "BackgroundMaxFrameRate";
        }
    }

    internal static VideoChoice Volume(string key, string label)
    {
        return new VideoChoice(key, label, "float", true,
            new string[] { "0", "0.25", "0.5", "0.6", "0.75", "0.8", "1" });
    }
}

internal static class PlayerVideoChoices
{
    internal const string ShortcutKey = "ForegroundSettingsHotkey";

    internal static bool IsOptionFormatError(Exception error)
    {
        return error is FormatException || error is XmlException;
    }

    internal static bool IsOptionAccessError(Exception error)
    {
        return error is IOException || error is UnauthorizedAccessException || IsOptionFormatError(error);
    }

    internal static bool ShortcutEnabled(IDictionary<string, string> choices)
    {
        string value;
        return !choices.TryGetValue(ShortcutKey, out value) || value == "1";
    }

    internal static readonly VideoChoice[] Fields = {
        new VideoChoice(ShortcutKey, "游戏前台 Ctrl+Shift+F10 打开设置", "launcher", "0", "1"),
        new VideoChoice("ForegroundMaxFrameRate", "前台帧率上限", "float",
                       "30", "45", "60", "90", "120", "144", "165", "240", "360"),
        new VideoChoice("BackgroundMaxFrameRate", "后台帧率上限", "float", "10", "15", "20", "30", "60"),
        new VideoChoice("RefreshRateLock", "刷新率锁定", "uint32", "0", "1"),
        new VideoChoice("TextureSize", "纹理档位", "uint32", "0", "1", "2"),
        new VideoChoice("EffectPerformance", "特效档位", "uint32", "0", "1", "2"),
        new VideoChoice("FXAAEnable", "快速抗锯齿", "uint32", "0", "1"),
        new VideoChoice("ShadowRendering", "阴影", "uint32", "0", "1"),
        new VideoChoice("BlurEffect", "模糊效果", "uint32", "0", "1"),
        new VideoChoice("BackGlowEffect", "背光效果", "uint32", "0", "1"),
        new VideoChoice("DofEffect", "景深", "uint32", "0", "1"),
        new VideoChoice("DynamicLight", "动态光照", "uint32", "0", "1"),
        new VideoChoice("ClimateEffect", "天气效果", "uint32", "0", "1"),
        new VideoChoice("EnableOffScreenEffect", "屏幕外特效", "bool", "false", "true"),
        new VideoChoice("BillboardRendering", "公告板渲染", "uint32", "0", "1"),
        new VideoChoice("LightMapQuality", "光照贴图档位", "uint32", "0", "1", "2", "3"),
        new VideoChoice("ObjectQuantity", "场景物体数量", "uint32", "0", "1", "2"),
        new VideoChoice("RenderingDistance", "可视距离", "float",
                        "580", "620", "720", "750", "760", "900", "920", "960", "1000"),
        new VideoChoice("StarFilterQuality", "星光滤镜档位", "int32", "0", "1", "2", "3"),
        new VideoChoice("BloomQuality", "泛光档位", "int32", "0", "1", "2", "3"),
        VideoChoice.Volume("MasterVolume", "总音量"),
        VideoChoice.Volume("EffectVolume", "音效音量"),
        VideoChoice.Volume("StreamVolume", "背景音量（流式）"),
        VideoChoice.Volume("UiVolume", "界面音量"),
        VideoChoice.Volume("AmbienceVolume", "环境音量")
    };

    private static string FileName(string root)
    {
        return Path.Combine(root, "launcher-player-video.xml");
    }

    private static XmlDocument ReadDocument(string root)
    {
        string path = FileName(root);
        var doc = ProfileSettings.ReadOptionalXml(path, 65536);
        if (doc == null)
        {
            var empty = new XmlDocument();
            empty.AppendChild(empty.CreateElement("PlayerVideo"));
            return empty;
        }
        if (doc.DocumentElement == null || doc.DocumentElement.Name != "PlayerVideo")
        {
            throw new FormatException("玩家画面设置根节点无效。");
        }
        return doc;
    }

    internal static Dictionary<string, string> Read(string root)
    {
        return ReadKnownChoices(ReadDocument(root).DocumentElement);
    }

    private static Dictionary<string, string> ReadKnownChoices(XmlElement element)
    {
        var choices = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var field in Fields)
        {
            string value = element.GetAttribute(field.Key);
            if (value.Length == 0)
            {
                continue;
            }
            if (Array.IndexOf(field.Values, value) < 0)
            {
                throw new FormatException("玩家画面设置值无效：" + field.Label);
            }
            choices.Add(field.Key, value);
        }
        return choices;
    }

    // Both the tray and --settings can edit this file. Apply only edits made in this window.
    internal static void SaveChanges(string root, IDictionary<string, string> opened,
                                     IDictionary<string, string> edited)
    {
        var changed = new List<VideoChoice>();
        foreach (var field in Fields)
        {
            if (ChoiceValue(opened, field.Key) != ChoiceValue(edited, field.Key))
            {
                changed.Add(field);
            }
        }
        if (changed.Count == 0)
        {
            return;
        }
        string lockPath = FileName(root) + ".edit-lock";
        using (var editLock = new FileStream(lockPath, FileMode.OpenOrCreate, FileAccess.ReadWrite,
                                             FileShare.None, 1, FileOptions.DeleteOnClose))
        {
            var document = ReadDocument(root);
            var latest = ReadKnownChoices(document.DocumentElement);
            foreach (var field in changed)
            {
                string next = ChoiceValue(edited, field.Key);
                string onDisk = ChoiceValue(latest, field.Key);
                if (onDisk != ChoiceValue(opened, field.Key) && onDisk != next)
                {
                    throw new IOException("“" + field.Label + "”已在另一窗口更改。请重新打开后选择此项。");
                }
                if (next == null)
                {
                    latest.Remove(field.Key);
                }
                else
                {
                    latest[field.Key] = next;
                }
            }
            WriteKnownChoices(root, document, latest);
        }
    }

    private static string ChoiceValue(IDictionary<string, string> choices, string key)
    {
        string value;
        return choices.TryGetValue(key, out value) ? value : null;
    }

    internal static void Write(string root, IDictionary<string, string> choices)
    {
        WriteKnownChoices(root, ReadDocument(root), choices);
    }

    // Later launcher versions may own other attributes or child nodes. Change registered scalar
    // fields only and preserve every unrelated part of the same document read under the edit lock.
    private static void WriteKnownChoices(string root, XmlDocument doc, IDictionary<string, string> choices)
    {
        var element = doc.DocumentElement;
        foreach (var field in Fields)
        {
            string value;
            if (!choices.TryGetValue(field.Key, out value))
            {
                element.RemoveAttribute(field.Key);
                continue;
            }
            if (Array.IndexOf(field.Values, value) < 0)
            {
                throw new ArgumentException("无效的画面设置：" + field.Label);
            }
            element.SetAttribute(field.Key, value);
        }
        Program.WritePlayerChoiceXml(FileName(root), doc);
    }

    // Sound options are nested stock fields. Never manufacture an Audio tree on unrecognised versions.
    private static XmlElement TypedChild(XmlElement parent, string name, string type)
    {
        if (parent == null)
        {
            return null;
        }
        XmlElement found = null;
        foreach (XmlNode node in parent.ChildNodes)
        {
            var child = node as XmlElement;
            if (child == null || child.Name != name)
            {
                continue;
            }
            if (found != null || child.GetAttribute("type") != type)
            {
                return null;
            }
            found = child;
        }
        return found;
    }

    internal static XmlElement VolumeNode(XmlElement options, string name)
    {
        var audio = TypedChild(options, "Audio", "AudioOption");
        var volume = TypedChild(audio, "volume", "VolumeInfo");
        var scalar = TypedChild(volume, name, "float");
        return scalar != null && scalar.HasAttribute("value") && !scalar.HasChildNodes ? scalar : null;
    }

    private static bool SetVolume(XmlElement options, VideoChoice field, string value)
    {
        var scalar = VolumeNode(options, field.Key);
        if (scalar == null || scalar.GetAttribute("value") == value)
        {
            return false;
        }
        scalar.SetAttribute("value", value);
        return true;
    }

    internal static bool Apply(string root, XmlElement options)
    {
        var choices = Read(root);
        bool changed = false;
        foreach (var field in Fields)
        {
            string value;
            if (field.Key != ShortcutKey && choices.TryGetValue(field.Key, out value))
            {
                changed |= field.IsVolume ? SetVolume(options, field, value)
                    : ProfileSettings.SetOption(options, field.Key, field.Type, value);
            }
        }
        return changed;
    }
}
}
