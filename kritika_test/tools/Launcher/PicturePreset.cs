// 【职责】从随启动器交付的四份真实硬件档读取画面项；不复制第二份数值表。
// 【入口】WinForms 画质按钮只修改本窗口；保存与下次启动仍走正式显式偏好流程。
// 【不变量】不覆盖独立帧率、刷新率、热键、音量或任何系统缓存预算。
// 【复核】逐档对比资源 XML、真实窗口取消和保存重开，以及下次启动原生 Option 形状。
using System;
using System.Collections.Generic;
using System.Xml;

namespace KritikaOfflineLauncher
{
internal sealed class PicturePreset
{
    internal readonly string Name;
    internal readonly string Label;

    private PicturePreset(string name, string label)
    {
        Name = name;
        Label = label;
    }

    internal static readonly PicturePreset[] All = {
        new PicturePreset("potato-512mb-720p-30fps", "节能"),
        new PicturePreset("desktop-mid-120fps", "均衡"),
        new PicturePreset("desktop-high-144hz", "高画质"),
        new PicturePreset("desktop-ultra-240hz", "极致")
    };

    internal Dictionary<string, string> Read(string root)
    {
        XmlElement options = ProfileSettings.ReadPictureOptions(root, Name);
        var values = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (VideoChoice field in PlayerVideoChoices.Fields)
        {
            if (!field.IsPicture)
            {
                continue;
            }
            XmlElement scalar = options[field.Key];
            string value = scalar == null ? null : scalar.GetAttribute("value");
            if (Array.IndexOf(field.Values, value) < 0)
            {
                throw new FormatException("画质预设缺少或不支持“" + field.Label + "”。");
            }
            values.Add(field.Key, value);
        }
        return values;
    }
}
}
