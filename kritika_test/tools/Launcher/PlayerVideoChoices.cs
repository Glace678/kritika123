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
    internal VideoChoice(string key, string label, string type, params string[] values)
    {
        Key = key;
        Label = label;
        Type = type;
        Values = values;
    }
}

internal static class PlayerVideoChoices
{
    internal static readonly VideoChoice[] Fields = {
        new VideoChoice("ForegroundMaxFrameRate", "前台帧率上限", "float",
                       "30", "45", "60", "90", "120", "144", "165", "240", "360"),
        new VideoChoice("BackgroundMaxFrameRate", "后台帧率上限", "float", "10", "15", "30", "60"),
        new VideoChoice("RefreshRateLock", "刷新率锁定", "uint32", "0", "1"),
        new VideoChoice("TextureSize", "纹理档位", "uint32", "0", "1", "2"),
        new VideoChoice("EffectPerformance", "特效档位", "uint32", "0", "1", "2"),
        new VideoChoice("FXAAEnable", "快速抗锯齿", "uint32", "0", "1"),
        new VideoChoice("ShadowRendering", "阴影", "uint32", "0", "1"),
        new VideoChoice("BlurEffect", "模糊效果", "uint32", "0", "1")
    };

    private static string FileName(string root)
    {
        return Path.Combine(root, "launcher-player-video.xml");
    }

    internal static Dictionary<string, string> Read(string root)
    {
        var choices = new Dictionary<string, string>(StringComparer.Ordinal);
        string path = FileName(root);
        if (!File.Exists(path))
        {
            return choices;
        }
        var doc = ProfileSettings.ReadXml(path, 65536);
        var element = doc.DocumentElement;
        if (element == null || element.Name != "PlayerVideo")
        {
            throw new FormatException("玩家画面设置根节点无效。");
        }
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

    internal static void Write(string root, IDictionary<string, string> choices)
    {
        var doc = new XmlDocument();
        var element = doc.CreateElement("PlayerVideo");
        doc.AppendChild(element);
        foreach (var field in Fields)
        {
            string value;
            if (!choices.TryGetValue(field.Key, out value))
            {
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

    internal static bool Apply(string root, XmlElement options)
    {
        var choices = Read(root);
        bool changed = false;
        foreach (var field in Fields)
        {
            string value;
            if (choices.TryGetValue(field.Key, out value))
            {
                changed |= ProfileSettings.SetOption(options, field.Key, field.Type, value);
            }
        }
        return changed;
    }
}
}
