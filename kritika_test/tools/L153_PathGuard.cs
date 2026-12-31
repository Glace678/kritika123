// 【模块职责】统一校验启动器 CLI 外部文件路径的根目录边界、重解析点与覆盖保护。
// 【上游入口与下游输出】供 KritikaLauncher.Main 在分发参数前拦截非法路径，输出规范化绝对路径或脱敏故障码。
// 【线程模型与不变量】无共享可变状态、纯只读文件系统查询；绝不写入或创建文件，故障信息不含敏感系统路径。
// 【安全修改指南（供人类与轻量 AI 阅读）】保持严格 C# 5.0 与 .NET 4.0 兼容，修改后须在隔离目录复测路径穿越与覆盖回归用例。
using System;
using System.IO;

namespace KritikaOfflineLauncher
{
internal sealed class L153PathGuardException : Exception
{
    public string FaultCode
    {
        get;
        private set;
    }

    public L153PathGuardException(string faultCode)
        : base(faultCode)
    {
        FaultCode = faultCode;
    }
}

internal static class L153PathGuard
{
    public const string FaultEmptyOrInvalid = "L153_PATH_EMPTY_OR_INVALID";
    public const string FaultUncOrDeviceBlocked = "L153_PATH_UNC_OR_DEVICE_BLOCKED";
    public const string FaultTraversalBlocked = "L153_PATH_TRAVERSAL_BLOCKED";
    public const string FaultSymlinkBlocked = "L153_PATH_SYMLINK_BLOCKED";
    public const string FaultOverwriteBlocked = "L153_PATH_OVERWRITE_BLOCKED";

    private static readonly char[] PathSeparators = new char[] { '\\', '/' };
    private static readonly string[] ReservedDeviceNames = new string[]
    {
        "CON", "PRN", "AUX", "NUL",
        "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
        "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9"
    };

    public static string ResolveConfinedPath(string baseRoot, string rawPath, bool allowExistingFile)
    {
        if (string.IsNullOrEmpty(baseRoot) || baseRoot.Trim().Length == 0)
        {
            throw new L153PathGuardException(FaultEmptyOrInvalid);
        }

        ValidateRawCharactersAndPrefixes(rawPath);
        ValidateSegments(rawPath);

        string canonicalRoot = NormalizeRoot(baseRoot);
        string requiredPrefix = BuildRequiredPrefix(canonicalRoot);
        string fullPath = ResolveFullPath(canonicalRoot, rawPath);

        if (!fullPath.StartsWith(requiredPrefix, StringComparison.OrdinalIgnoreCase) ||
            fullPath.Length <= requiredPrefix.Length)
        {
            throw new L153PathGuardException(FaultTraversalBlocked);
        }

        CheckReparsePoints(canonicalRoot, fullPath);
        CheckOverwrite(fullPath, allowExistingFile);
        return fullPath;
    }

    public static bool TryGuardCliArgs(string baseRoot, string[] args, out string[] sanitizedArgs, out string faultCode)
    {
        faultCode = null;
        if (args == null || args.Length == 0)
        {
            sanitizedArgs = new string[0];
            return true;
        }

        sanitizedArgs = (string[])args.Clone();
        try
        {
            if (string.Equals(sanitizedArgs[0], "--p9-frame-report", StringComparison.OrdinalIgnoreCase))
            {
                GuardFrameReportArgs(baseRoot, sanitizedArgs);
                return true;
            }

            GuardOutputOptionArgs(baseRoot, sanitizedArgs);
            return true;
        }
        catch (L153PathGuardException error)
        {
            sanitizedArgs = null;
            faultCode = error.FaultCode;
            return false;
        }
    }

    private static void GuardFrameReportArgs(string baseRoot, string[] args)
    {
        if (args.Length >= 2)
        {
            args[1] = ResolveConfinedPath(baseRoot, args[1], true);
        }
        if (args.Length >= 3)
        {
            args[2] = ResolveConfinedPath(baseRoot, args[2], false);
        }
    }

    private static void GuardOutputOptionArgs(string baseRoot, string[] args)
    {
        for (int index = 0; index < args.Length; index++)
        {
            string option = args[index] == null ? string.Empty : args[index].ToLowerInvariant();
            if (!IsConfinedOutputOption(option))
            {
                continue;
            }
            if (index + 1 >= args.Length)
            {
                continue;
            }
            string candidate = args[index + 1];
            if (candidate != null && candidate.StartsWith("--", StringComparison.Ordinal))
            {
                continue;
            }
            args[index + 1] = ResolveConfinedPath(baseRoot, candidate, false);
            index++;
        }
    }

    private static bool IsConfinedOutputOption(string option)
    {
        return option == "--self-test-out" ||
               option == "--perf-diagnose-out" ||
               option == "--compat-report-out" ||
               option == "--perf-trace";
    }

    private static void ValidateRawCharactersAndPrefixes(string rawPath)
    {
        if (string.IsNullOrEmpty(rawPath) || rawPath.Trim().Length == 0)
        {
            throw new L153PathGuardException(FaultEmptyOrInvalid);
        }

        for (int i = 0; i < rawPath.Length; i++)
        {
            if (rawPath[i] < 0x20)
            {
                throw new L153PathGuardException(FaultEmptyOrInvalid);
            }
        }

        if (rawPath.StartsWith("\\\\", StringComparison.Ordinal) ||
            rawPath.StartsWith("//", StringComparison.Ordinal))
        {
            throw new L153PathGuardException(FaultUncOrDeviceBlocked);
        }
    }

    private static void ValidateSegments(string rawPath)
    {
        string[] segments = rawPath.Split(PathSeparators);
        for (int i = 0; i < segments.Length; i++)
        {
            string segment = segments[i];
            if (segment.Length == 0)
            {
                continue;
            }
            if (segment == "..")
            {
                throw new L153PathGuardException(FaultTraversalBlocked);
            }
            ValidateSegmentDriveAndColon(rawPath, segment, i);
            ValidateSegmentName(segment);
        }
    }

    private static void ValidateSegmentDriveAndColon(string rawPath, string segment, int index)
    {
        int colon = segment.IndexOf(':');
        if (colon < 0)
        {
            return;
        }
        bool isDrivePrefix = index == 0 && segment.Length == 2 && colon == 1 && IsAsciiLetter(segment[0]);
        if (!isDrivePrefix)
        {
            throw new L153PathGuardException(FaultUncOrDeviceBlocked);
        }
        if (rawPath.Length < 3 || (rawPath[2] != '\\' && rawPath[2] != '/'))
        {
            throw new L153PathGuardException(FaultTraversalBlocked);
        }
    }

    private static void ValidateSegmentName(string segment)
    {
        string trimmed = segment.TrimEnd(' ', '.');
        int dotIndex = trimmed.IndexOf('.');
        string stem = dotIndex >= 0 ? trimmed.Substring(0, dotIndex) : trimmed;
        for (int i = 0; i < ReservedDeviceNames.Length; i++)
        {
            if (string.Equals(stem, ReservedDeviceNames[i], StringComparison.OrdinalIgnoreCase))
            {
                throw new L153PathGuardException(FaultUncOrDeviceBlocked);
            }
        }

        if (segment != "." && (segment.EndsWith(" ", StringComparison.Ordinal) ||
            segment.EndsWith(".", StringComparison.Ordinal)))
        {
            throw new L153PathGuardException(FaultEmptyOrInvalid);
        }
    }

    private static string NormalizeRoot(string baseRoot)
    {
        try
        {
            string fullRoot = Path.GetFullPath(baseRoot);
            string drive = Path.GetPathRoot(fullRoot);
            if (fullRoot.Length <= drive.Length)
            {
                return drive;
            }
            return fullRoot.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
        }
        catch (ArgumentException)
        {
            throw new L153PathGuardException(FaultEmptyOrInvalid);
        }
        catch (NotSupportedException)
        {
            throw new L153PathGuardException(FaultEmptyOrInvalid);
        }
        catch (PathTooLongException)
        {
            throw new L153PathGuardException(FaultEmptyOrInvalid);
        }
    }

    private static string BuildRequiredPrefix(string canonicalRoot)
    {
        string sep = Path.DirectorySeparatorChar.ToString();
        if (canonicalRoot.EndsWith(sep, StringComparison.Ordinal))
        {
            return canonicalRoot;
        }
        return canonicalRoot + Path.DirectorySeparatorChar;
    }

    private static string ResolveFullPath(string canonicalRoot, string rawPath)
    {
        bool rawHasWindowsDrive = rawPath.Length >= 2 && rawPath[1] == ':' && IsAsciiLetter(rawPath[0]);
        bool rootHasWindowsDrive = canonicalRoot.Length >= 2 && canonicalRoot[1] == ':' &&
            IsAsciiLetter(canonicalRoot[0]);
        if (rawHasWindowsDrive && !rootHasWindowsDrive)
        {
            throw new L153PathGuardException(FaultTraversalBlocked);
        }

        string normalizedRaw = Path.DirectorySeparatorChar == '/'
            ? rawPath.Replace('\\', '/')
            : rawPath;
        try
        {
            string combined = Path.IsPathRooted(normalizedRaw)
                ? normalizedRaw
                : Path.Combine(canonicalRoot, normalizedRaw);
            return Path.GetFullPath(combined);
        }
        catch (ArgumentException)
        {
            throw new L153PathGuardException(FaultEmptyOrInvalid);
        }
        catch (NotSupportedException)
        {
            throw new L153PathGuardException(FaultEmptyOrInvalid);
        }
        catch (PathTooLongException)
        {
            throw new L153PathGuardException(FaultEmptyOrInvalid);
        }
    }

    private static void CheckReparsePoints(string canonicalRoot, string fullPath)
    {
        string cursor = fullPath;
        while (!string.IsNullOrEmpty(cursor))
        {
            if (IsReparsePoint(cursor))
            {
                throw new L153PathGuardException(FaultSymlinkBlocked);
            }
            if (string.Equals(cursor, canonicalRoot, StringComparison.OrdinalIgnoreCase))
            {
                break;
            }
            string parent = Path.GetDirectoryName(cursor);
            if (string.IsNullOrEmpty(parent) || parent.Length < canonicalRoot.Length)
            {
                break;
            }
            cursor = parent;
        }
    }

    private static bool IsReparsePoint(string path)
    {
        try
        {
            FileAttributes attributes = File.GetAttributes(path);
            return (attributes & FileAttributes.ReparsePoint) != 0;
        }
        catch (FileNotFoundException)
        {
            return false;
        }
        catch (DirectoryNotFoundException)
        {
            return false;
        }
        catch (UnauthorizedAccessException)
        {
            throw new L153PathGuardException(FaultSymlinkBlocked);
        }
        catch (IOException)
        {
            throw new L153PathGuardException(FaultSymlinkBlocked);
        }
    }

    private static void CheckOverwrite(string fullPath, bool allowExistingFile)
    {
        if (Directory.Exists(fullPath))
        {
            throw new L153PathGuardException(FaultOverwriteBlocked);
        }
        if (!allowExistingFile && File.Exists(fullPath))
        {
            throw new L153PathGuardException(FaultOverwriteBlocked);
        }
    }

    private static bool IsAsciiLetter(char ch)
    {
        return (ch >= 'A' && ch <= 'Z') || (ch >= 'a' && ch <= 'z');
    }
}
}
