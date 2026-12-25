// 【模块职责】读取原版系统配置与基础标量。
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
    private const int MiB = 1024 * 1024;
    private const string FastDirectory = "fast_overlay_p4";
    private static readonly HashSet<string> SupportedFastPaths =
        new HashSet<string>(StringComparer.Ordinal) { "PerformanceStateReferenceTable.xml",
                                                      "DefaultHigh.xml",
                                                      "DefaultMedium.xml",
                                                      "DefaultLow.xml",
                                                      "Database/FontConfig.txt",
                                                      "Database/FontConfig_zh-Hans.txt",
                                                      "Database/GlobalPreloading.xml",
                                                      "Database/MapRenderTimeInfo.xml" };

    public XmlElement System;
    public XmlElement Option;
    public int WarmupMiB = 64;

    public static ProfileSettings Read(string root, LaunchOptions options)
    {
        ProfileSettings result = new ProfileSettings();
        if (options.Profile == LaunchOptions.Baseline)
        {
            result.WarmupMiB = 0;
        }

        if (LaunchOptions.IsNamedProfile(options.Profile))
        {
            string file = Path.Combine(root, "profiles", options.Profile + ".xml");
            if (LaunchOptions.IsP9Profile(options.Profile))
            {
                file = Path.Combine(root, "profiles", "p9", options.Profile + ".xml");
            }

            if (LaunchOptions.IsP6Profile(options.Profile))
            {
                file = Path.Combine(root, "profiles", "p6", options.Profile + ".xml");
            }

            XmlElement spec = ReadXml(file, 65536).DocumentElement;
            if (spec == null || spec.Name != "KritikaProfile" || spec.GetAttribute("name") != options.Profile)
            {
                throw new FormatException("配置档与名称不匹配。");
            }

            result.System = RequiredChild(spec, "System");
            result.Option = RequiredChild(spec, "Option");
            if (!int.TryParse(spec.GetAttribute("warmupMiB"), out result.WarmupMiB) || result.WarmupMiB < 0 ||
                result.WarmupMiB > 1024)
            {
                throw new FormatException("配置档预热预算超界。");
            }

            ValidateSystem(result.System);
            ValidateOption(result.Option);
        }
        if (options.UseFastOverlay)
        {
            VerifyFastOverlay(root);
        }

        return result;
    }

    private static XmlElement RequiredChild(XmlElement element, string name)
    {
        XmlNodeList nodes = element.SelectNodes(name);
        if (nodes.Count != 1)
        {
            throw new FormatException("预设节点缺失或有重复：" + name);
        }

        return (XmlElement)nodes[0];
    }

    public static XmlDocument ReadXml(string path, long limit)
    {
        using (var file = File.OpenRead(path))
        {
            if (file.Length > limit)
            {
                throw new FormatException("XML 大小超限。");
            }
            return ReadXml(file, limit);
        }
    }

    // A missing optional file permits defaults. An unreadable existing file does not.
    internal static XmlDocument ReadOptionalXml(string path, long limit)
    {
        try
        {
            return ReadXml(path, limit);
        }
        catch (FileNotFoundException)
        {
            return null;
        }
        catch (DirectoryNotFoundException)
        {
            return null;
        }
    }

    private static XmlDocument ReadXml(Stream source, long limit)
    {
        XmlReaderSettings settings = new XmlReaderSettings();
        settings.DtdProcessing = DtdProcessing.Prohibit;
        settings.XmlResolver = null;
        settings.MaxCharactersInDocument = limit;
        XmlDocument doc = new XmlDocument();
        doc.PreserveWhitespace = true;
        doc.XmlResolver = null;
        using (XmlReader reader = XmlReader.Create(source, settings))
        {
            doc.Load(reader);
        }

        return doc;
    }

    internal static XmlElement ReadPictureOptions(string root, string name)
    {
        string file = Path.Combine(root, "profiles", "p9", name + ".xml");
        XmlElement spec;
        XmlDocument local = ReadOptionalXml(file, 65536);
        if (local != null)
        {
            spec = local.DocumentElement;
        }
        else
        {
            string resource = "Kritika.Picture." + name;
            using (Stream input = typeof(ProfileSettings).Assembly.GetManifestResourceStream(resource))
            {
                if (input == null)
                {
                    throw new FileNotFoundException("此安装缺少画质预设：" + name);
                }
                spec = ReadXml(input, 65536).DocumentElement;
            }
        }
        if (spec == null || spec.Name != "KritikaProfile" || spec.GetAttribute("name") != name)
        {
            throw new FormatException("画质预设与名称不匹配。");
        }
        XmlElement options = RequiredChild(spec, "Option");
        ValidateOption(options);
        return options;
    }

    private static bool OneOf(string input, params string[] values)
    {
        return Array.IndexOf(values, input) >= 0;
    }

    private static void ValidateSystem(XmlElement system)
    {
        long caches = 0;
        HashSet<string> used = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (XmlElement section in Elements(system))
        {
            foreach (XmlElement prop in Elements(section))
            {
                string propertyKey = section.Name + "/" + prop.Name;
                string value = prop.GetAttribute("value");
                if (!used.Add(propertyKey) || prop.HasChildNodes || prop.Attributes.Count != 1)
                {
                    throw new FormatException("配置档包含重复或非叶子值。");
                }

                int cacheSize;
                if (TryValidateCache(propertyKey, value, out cacheSize))
                {
                    caches += cacheSize;
                }
                else
                {
                    ValidateScalarSetting(propertyKey, value);
                }
            }
        }

        if (caches > 512 * MiB)
        {
            throw new FormatException("缓存总预算超过 512 MiB。");
        }
    }

    private static bool TryValidateCache(string propertyKey, string value, out int cacheSize)
    {
        switch (propertyKey)
        {
        case "Cache/AnimationFormatCacheMemory":
        case "Cache/SkeletonFormatCacheMemory":
        case "Cache/BlendingFormatCacheMemory":
        case "Cache/MeshFormatCacheMemory":
        case "Cache/AnimationMeshCacheMemory":
        case "Cache/StaticMeshCacheMemory":
        case "Cache/SharedTextureCacheMemory":
        case "Cache/SharedEffectTextureCacheMemory":
        case "Cache/SharedMapObjectTextureCacheMemory":
        case "Cache/Sample2DCacheMemory":
        case "Cache/Sample3DCacheMemory":
            if (!int.TryParse(value, NumberStyles.None, CultureInfo.InvariantCulture, out cacheSize) ||
                cacheSize < 4 * MiB || cacheSize > 128 * MiB || cacheSize % MiB != 0)
            {
                throw new FormatException("单项缓存超界：" + propertyKey);
            }
            return true;
        default:
            cacheSize = 0;
            return false;
        }
    }

    private static void ValidateScalarSetting(string propertyKey, string value)
    {
        switch (propertyKey)
        {
        case "Graphics/BackgroundLoadMipmap":
        case "preload/usemappreload":
        case "Physx/loadstaticobject":
            RequireAllowedValues(value, "布尔值不符合配置档规范。", "true");
            break;
        case "dev/useSendBackgroundThread":
            RequireAllowedValues(value, "布尔值不符合配置档规范：" + propertyKey, "true", "false");
            break;
        case "dev/emptyworkingset":
        case "Physx/enablevisualization":
        case "Effect/Debugging":
            RequireAllowedValues(value, "布尔值不符合配置档规范。", "false");
            break;
        case "Effect/UseParticleThread":
        case "preload/UseThread":
        case "preload/UseMaterialPreload":
        case "preload/FmodEventPreload":
            RequireAllowedValues(value, propertyKey, "0", "1");
            break;
        case "shadow/distance":
            RequireIntegerRange(value, propertyKey, 80, 400);
            break;
        case "Physx/timestepinverse":
            RequireIntegerRange(value, propertyKey, 30, 240);
            break;
        case "Physx/interation":
            RequireAllowedValues(value, propertyKey, "8", "10", "12", "16");
            break;
        case "Physx/gpuHeapSize":
            RequireAllowedValues(value, propertyKey, "32");
            break;
        case "Physx/hwPageMax":
            RequireAllowedValues(value, propertyKey, "256");
            break;
        case "Physx/hwConvexMax":
            RequireAllowedValues(value, propertyKey, "2048");
            break;
        default:
            throw new FormatException("预设包含未批准的系统节点：" + propertyKey);
        }
    }

    private static void RequireAllowedValues(string value, string error, params string[] allowed)
    {
        if (!OneOf(value, allowed))
        {
            throw new FormatException(error);
        }
    }

    private static void RequireIntegerRange(string value, string error, int minimum, int maximum)
    {
        int number;
        if (!int.TryParse(value, NumberStyles.None, CultureInfo.InvariantCulture, out number) ||
            number < minimum || number > maximum)
        {
            throw new FormatException(error);
        }
    }

    private static IEnumerable<XmlElement> Elements(XmlElement node)
    {
        foreach (XmlNode child in node.ChildNodes)
        {
            XmlElement element = child as XmlElement;
            if (element != null)
            {
                yield return element;
            }
        }
    }

    private const string EcoVramDirectory = "fast_overlay_eco_vram";
}
}
