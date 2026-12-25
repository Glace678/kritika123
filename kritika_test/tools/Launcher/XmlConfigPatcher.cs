// 【模块职责】校验和应用原版选项。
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

    private static void ValidateOption(XmlElement option)
    {
        HashSet<string> seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (XmlElement child in Elements(option))
        {
            if (!seen.Add(child.Name) || child.HasChildNodes || child.Attributes.Count != 2)
            {
                throw new FormatException("重复或无效的 Option 值。");
            }

            ValidateOptionValue(child);
        }
    }

    private static void ValidateOptionValue(XmlElement child)
    {
        string type = child.GetAttribute("type");
        string val = child.GetAttribute("value");
        if (child.Name == "EnableOffScreenEffect")
        {
            if (type != "bool" || !OneOf(val, "true", "false"))
            {
                throw new FormatException("Option 布尔值无效：" + child.Name);
            }
            return;
        }
        int min, max, value;
        string expected;
        OptionRange(child.Name, out expected, out min, out max);
        if (type != expected ||
            !int.TryParse(val, NumberStyles.None, CultureInfo.InvariantCulture, out value) || value < min ||
            value > max)
        {
            throw new FormatException("Option 类型或取值超界：" + child.Name);
        }
    }

    private static void OptionRange(string name, out string expected, out int min, out int max)
    {
        expected = "uint32";
        min = 0;
        max = 1;
        switch (name)
        {
        case "ForegroundMaxFrameRate":
            min = 20;
            max = 360;
            expected = "float";
            break;
        case "BackgroundMaxFrameRate":
            min = 10;
            max = 60;
            expected = "float";
            break;
        case "RenderingDistance":
            min = 100;
            max = 1000;
            expected = "float";
            break;
        case "StarFilterQuality":
        case "BloomQuality":
            max = 3;
            expected = "int32";
            break;
        case "LightMapQuality":
            max = 3;
            break;
        case "ObjectQuantity":
        case "EffectPerformance":
        case "TextureSize":
            max = 2;
            break;
        case "FXAAEnable":
        case "ShadowRendering":
        case "BlurEffect":
        case "RefreshRateLock":
        case "BackGlowEffect":
        case "DofEffect":
        case "DynamicLight":
        case "ClimateEffect":
        case "BillboardRendering":
            break;
        default:
            throw new FormatException("未批准的 Option 节点：" + name);
        }
    }

    public static XmlElement Child(XmlElement parent, string name, bool create)
    {
        XmlElement found = null;
        foreach (XmlElement element in Elements(parent))
        {
            if (!string.Equals(element.Name, name, StringComparison.OrdinalIgnoreCase))
            {
                continue;
            }

            if (found != null)
            {
                throw new FormatException("原文件有重名节点：" + name);
            }

            found = element;
        }
        if (found == null && create)
        {
            found = parent.OwnerDocument.CreateElement(name);
            parent.AppendChild(found);
        }
        return found;
    }

    public static bool SetOption(XmlElement parent, string name, string kind, string val)
    {
        XmlElement child = Child(parent, name, true);
        if (child.GetAttribute("type") == kind && child.GetAttribute("value") == val)
        {
            return false;
        }

        child.SetAttribute("type", kind);
        child.SetAttribute("value", val);
        return true;
    }

    public bool ApplyOption(XmlElement target, LaunchOptions flags, int? matchedFps, string root)
    {
        bool changed = false;
        if (Option != null)
        {
            foreach (XmlElement option in Elements(Option))
            {
                changed |=
                    SetOption(target, option.Name, option.GetAttribute("type"), option.GetAttribute("value"));
            }
        }

        if (matchedFps.HasValue)
        {
            changed |= SetOption(target, "ForegroundMaxFrameRate", "float",
                                 matchedFps.Value.ToString(CultureInfo.InvariantCulture));
        }

        if (flags.Profile != LaunchOptions.Baseline)
        {
            changed |= PlayerVideoChoices.Apply(root, target);
        }

        if (flags.Fps != null)
        {
            changed |= SetOption(target, "ForegroundMaxFrameRate", "float", flags.Fps);
        }

        if (flags.RefreshLock != null)
        {
            changed |= SetOption(target, "RefreshRateLock", "uint32", flags.RefreshLock);
        }

        return changed;
    }
}
}
