// 【模块职责】提供单行命令防注入校验、安全本机路径/父目录防卫与空值安全 JSON 键读取辅助方法。
// 【上游入口与下游输出】供 GM 攻略子进程及批量审计导出在写锁解除后调用；纯内存校验，不触碰文件系统或网络。
// 【线程模型与不变量】全部为无状态静态方法，线程安全且无副作用；严禁静默截断多行载荷或吞掉非法路径。
// 【安全修改指南（供人类与轻量 AI 阅读）】保持 C# 5 / .NET 4.0+ 零外部依赖与 /warnaserror；改动后须复跑 L152_PathAndInputSanitizerTest。
using System;
using System.Collections.Generic;

namespace Kritika
{
internal static partial class GmBatchAuditExporter
{
    internal const int MaxCommandLength = 24500;

    private static readonly char[] LocalPathSeparators = new char[] { '\\', '/' };

    private static readonly HashSet<string> LocalReservedDeviceNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
    {
        "CON", "PRN", "AUX", "NUL",
        "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
        "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9"
    };

    internal static bool ValidateSingleLineCommand(string command, out string error)
    {
        error = string.Empty;
        if (string.IsNullOrEmpty(command))
        {
            error = "命令不能为空。";
            return false;
        }
        if (command.Length > MaxCommandLength)
        {
            error = "命令长度超出单行上限。";
            return false;
        }
        string controlError = FindCommandControlError(command);
        if (controlError.Length > 0)
        {
            error = controlError;
            return false;
        }
        if (command.Trim().Length == 0)
        {
            error = "命令不能仅包含空白字符。";
            return false;
        }
        return true;
    }

    internal static bool TryGetNonEmptyParentDirectory(string path, out string parentDir)
    {
        parentDir = string.Empty;
        if (string.IsNullOrWhiteSpace(path) || HasControlChar(path) || IsUncPrefix(path) || HasTraversalSegment(path))
        {
            return false;
        }
        int lastSep = path.LastIndexOfAny(LocalPathSeparators);
        if (lastSep < 0)
        {
            return false;
        }
        if (IsRootOnlyPath(path))
        {
            return false;
        }
        string candidate = ExtractParentSlice(path, lastSep);
        if (string.IsNullOrWhiteSpace(candidate))
        {
            return false;
        }
        parentDir = candidate;
        return true;
    }

    internal static bool ValidateSafeLocalPath(string path, string baseDirectory, out string error)
    {
        error = string.Empty;
        string normalizedPath;
        bool pathIsDrive;
        bool pathIsRooted;
        if (!TryValidateAndNormalizePath(path, out normalizedPath, out pathIsDrive, out pathIsRooted, out error))
        {
            return false;
        }
        if (string.IsNullOrWhiteSpace(baseDirectory))
        {
            return ValidateStandalonePath(path, pathIsRooted, out error);
        }
        return ValidatePathAgainstBase(normalizedPath, pathIsDrive, pathIsRooted, baseDirectory, out error);
    }

    internal static bool TryGetRequiredString(IDictionary<string, object> dict, string key, out string value)
    {
        value = string.Empty;
        if (dict == null || string.IsNullOrEmpty(key))
        {
            return false;
        }
        object raw;
        if (!dict.TryGetValue(key, out raw) || raw == null)
        {
            return false;
        }
        string text = raw as string;
        if (string.IsNullOrWhiteSpace(text))
        {
            return false;
        }
        value = text;
        return true;
    }

    internal static bool TryGetRequiredString(IDictionary<string, string> dict, string key, out string value)
    {
        value = string.Empty;
        if (dict == null || string.IsNullOrEmpty(key))
        {
            return false;
        }
        string text;
        if (!dict.TryGetValue(key, out text) || string.IsNullOrWhiteSpace(text))
        {
            return false;
        }
        value = text;
        return true;
    }

    internal static bool TryGetRequiredBool(IDictionary<string, object> dict, string key, out bool value)
    {
        value = false;
        if (dict == null || string.IsNullOrEmpty(key))
        {
            return false;
        }
        object raw;
        if (!dict.TryGetValue(key, out raw) || !(raw is bool))
        {
            return false;
        }
        value = (bool)raw;
        return true;
    }

    private static string FindCommandControlError(string command)
    {
        for (int i = 0; i < command.Length; i++)
        {
            char ch = command[i];
            if (ch == '\r' || ch == '\n' || ch == '\u0085' || ch == '\u2028' || ch == '\u2029')
            {
                return "命令仅支持单行输入，禁止包含换行符。";
            }
            if (ch == '\0')
            {
                return "命令禁止包含空字符 (NUL)。";
            }
            if (ch < 0x20 || ch == 0x7F)
            {
                return "命令禁止包含 ASCII 控制字符。";
            }
        }
        return string.Empty;
    }

    private static bool ValidateStandalonePath(string rawPath, bool pathIsRooted, out string error)
    {
        error = string.Empty;
        if (!pathIsRooted)
        {
            error = "路径必须为本机绝对路径。";
            return false;
        }
        string parentDir;
        if (!TryGetNonEmptyParentDirectory(rawPath, out parentDir))
        {
            error = "路径缺少有效的非空父目录。";
            return false;
        }
        return true;
    }

    private static bool ValidatePathAgainstBase(
        string normalizedPath, bool pathIsDrive, bool pathIsRooted, string baseDirectory, out string error)
    {
        string normalizedBase;
        bool baseIsDrive;
        bool baseIsRooted;
        if (!TryValidateAndNormalizePath(baseDirectory, out normalizedBase, out baseIsDrive, out baseIsRooted, out error))
        {
            error = "基目录无效：" + error;
            return false;
        }
        if (!baseIsRooted)
        {
            error = "基目录必须为本机绝对路径。";
            return false;
        }
        string effective = ResolveEffectivePath(normalizedPath, pathIsDrive, pathIsRooted, normalizedBase, baseIsDrive);
        if (effective.Length == 0)
        {
            error = "路径与基目录根类型不一致。";
            return false;
        }
        if (!IsWithinBase(effective, normalizedBase, baseIsDrive))
        {
            error = "路径超出允许的基目录范围。";
            return false;
        }
        string parentDir;
        if (!TryGetNonEmptyParentDirectory(effective, out parentDir))
        {
            error = "路径缺少有效的非空父目录。";
            return false;
        }
        return true;
    }

    private static string ResolveEffectivePath(
        string normalizedPath, bool pathIsDrive, bool pathIsRooted, string normalizedBase, bool baseIsDrive)
    {
        if (!pathIsRooted)
        {
            return normalizedBase.EndsWith("/", StringComparison.Ordinal)
                ? normalizedBase + normalizedPath
                : normalizedBase + "/" + normalizedPath;
        }
        if (pathIsDrive != baseIsDrive)
        {
            return string.Empty;
        }
        return normalizedPath;
    }

    private static bool IsWithinBase(string candidate, string normalizedBase, bool caseInsensitive)
    {
        StringComparison cmp = caseInsensitive ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal;
        if (string.Equals(candidate, normalizedBase, cmp))
        {
            return true;
        }
        string prefix = normalizedBase.EndsWith("/", StringComparison.Ordinal)
            ? normalizedBase
            : normalizedBase + "/";
        return candidate.StartsWith(prefix, cmp);
    }

    private static bool TryValidateAndNormalizePath(
        string path, out string normalized, out bool isDrive, out bool isRooted, out string error)
    {
        normalized = string.Empty;
        isDrive = false;
        isRooted = false;
        error = string.Empty;
        if (string.IsNullOrWhiteSpace(path))
        {
            error = "路径不能为空。";
            return false;
        }
        if (HasControlChar(path))
        {
            error = "路径禁止包含控制字符。";
            return false;
        }
        if (IsUncPrefix(path))
        {
            error = "禁止使用 UNC 网络共享或设备前缀路径。";
            return false;
        }
        return NormalizeSegments(path, out normalized, out isDrive, out isRooted, out error);
    }

    private static bool NormalizeSegments(
        string path, out string normalized, out bool isDrive, out bool isRooted, out string error)
    {
        normalized = string.Empty;
        isDrive = IsWindowsDriveRooted(path);
        isRooted = isDrive || path[0] == '/' || path[0] == '\\';
        error = string.Empty;
        string root = ExtractRootPrefix(path, isDrive, isRooted);
        string body = root.Length > 0 ? path.Substring(root.Length) : path;
        var clean = new List<string>();
        if (!CollectCleanSegments(body, clean, out error))
        {
            return false;
        }
        normalized = root + string.Join("/", clean.ToArray());
        return true;
    }

    private static bool CollectCleanSegments(string body, List<string> clean, out string error)
    {
        error = string.Empty;
        string[] parts = body.Split(LocalPathSeparators, StringSplitOptions.RemoveEmptyEntries);
        for (int i = 0; i < parts.Length; i++)
        {
            string segment = parts[i];
            if (segment == ".")
            {
                continue;
            }
            if (segment == "..")
            {
                error = "路径禁止包含上级目录穿越段 (..)。";
                return false;
            }
            if (!ValidateSegmentName(segment, out error))
            {
                return false;
            }
            clean.Add(segment);
        }
        return true;
    }

    private static bool ValidateSegmentName(string segment, out string error)
    {
        error = string.Empty;
        if (segment.IndexOf(':') >= 0)
        {
            error = "路径段禁止包含驱动器相对路径或备用数据流冒号。";
            return false;
        }
        int dot = segment.IndexOf('.');
        string baseName = dot >= 0 ? segment.Substring(0, dot) : segment;
        baseName = baseName.TrimEnd(' ');
        if (LocalReservedDeviceNames.Contains(baseName))
        {
            error = "路径禁止包含 Windows 保留设备名。";
            return false;
        }
        return true;
    }

    private static bool HasControlChar(string value)
    {
        for (int i = 0; i < value.Length; i++)
        {
            char ch = value[i];
            if (ch < 0x20 || ch == 0x7F)
            {
                return true;
            }
        }
        return false;
    }

    private static bool IsUncPrefix(string path)
    {
        return path.StartsWith(@"\\", StringComparison.Ordinal) || path.StartsWith("//", StringComparison.Ordinal);
    }

    private static bool HasTraversalSegment(string path)
    {
        string[] parts = path.Split(LocalPathSeparators, StringSplitOptions.RemoveEmptyEntries);
        for (int i = 0; i < parts.Length; i++)
        {
            if (parts[i] == "..")
            {
                return true;
            }
        }
        return false;
    }

    private static bool IsWindowsDriveRooted(string path)
    {
        if (path.Length < 3 || path[1] != ':')
        {
            return false;
        }
        char drive = path[0];
        bool asciiLetter = (drive >= 'A' && drive <= 'Z') || (drive >= 'a' && drive <= 'z');
        return asciiLetter && (path[2] == '\\' || path[2] == '/');
    }

    private static bool IsRootOnlyPath(string path)
    {
        if (IsWindowsDriveRooted(path))
        {
            return path.Substring(2).Trim(LocalPathSeparators).Length == 0;
        }
        return path.Trim(LocalPathSeparators).Length == 0;
    }

    private static string ExtractParentSlice(string path, int lastSep)
    {
        if (lastSep == 0)
        {
            return path.Substring(0, 1);
        }
        if (IsWindowsDriveRooted(path) && lastSep == 2)
        {
            return path.Substring(0, 3);
        }
        return path.Substring(0, lastSep);
    }

    private static string ExtractRootPrefix(string path, bool isDrive, bool isRooted)
    {
        if (isDrive)
        {
            return char.ToUpperInvariant(path[0]) + ":/";
        }
        if (isRooted)
        {
            return "/";
        }
        return string.Empty;
    }
}
}
