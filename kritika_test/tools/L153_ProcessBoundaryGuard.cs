// 【模块职责】在启动器入口与受控子进程边界提供参数转义、绝对路径解析、重解析点阻断与脚本哈希核验。
// 【上游入口与下游输出】由 KritikaLauncher.Main 与回归测试调用；违例时抛出携带结构化故障码的异常。
// 【线程模型与不变量】纯静态无状态工具，不写磁盘或注册表；严格遵守 C# 5.0 / .NET 4.0 语法与 API。
// 【安全修改指南（供人类与轻量 AI 阅读）】改动故障码、受检路径或脚本哈希后须同步更新回归测试并复测编译。
using System;
using System.IO;
using System.Security.Cryptography;
using System.Text;

namespace KritikaOfflineLauncher
{
internal sealed class L153BoundaryViolationException : InvalidOperationException
{
    public readonly string Code;

    public L153BoundaryViolationException(string code, string detail)
        : base(code + ": " + detail)
    {
        Code = code;
    }
}

internal static class L153ProcessBoundaryGuard
{
    internal const string CodeReparsePointDenied = "L153_REPARSE_POINT_DENIED";
    internal const string CodeProcReparseBlocked = CodeReparsePointDenied;
    internal const string CodeArgEscapeBlocked = "L153_ARG_ESCAPE_BLOCKED";
    internal const string CodeScriptHashMismatch = "L153_SCRIPT_HASH_MISMATCH";

    // Fixed SHA-256 of reviewed kritika_test/tools/p6-combo.ps1 (matches overlay.sha256).
    internal const string ExpectedP6ComboScriptSha256 =
        "16e62b43b507bab0cc69ef3aec1eebd212afc6a1c845b6c3d2e4f96b1326e8a3";

    // Follows Microsoft CommandLineToArgvW / CreateProcess escaping rules.
    internal static string QuoteWin32Argument(string argument)
    {
        if (argument == null)
        {
            throw new ArgumentNullException("argument");
        }
        if (argument.Length == 0)
        {
            return "\"\"";
        }
        bool needsQuotes = false;
        for (int i = 0; i < argument.Length; i++)
        {
            char c = argument[i];
            if (c == '\0')
            {
                throw new L153BoundaryViolationException(CodeArgEscapeBlocked, "参数包含非法空字符。");
            }
            if (c == '"' || char.IsWhiteSpace(c))
            {
                needsQuotes = true;
            }
        }
        if (!needsQuotes)
        {
            return argument;
        }
        return BuildQuotedArgument(argument);
    }

    private static string BuildQuotedArgument(string argument)
    {
        StringBuilder sb = new StringBuilder(argument.Length + 8);
        sb.Append('"');
        int backslashes = 0;
        for (int i = 0; i < argument.Length; i++)
        {
            char c = argument[i];
            if (c == '\\')
            {
                backslashes++;
            }
            else if (c == '"')
            {
                sb.Append('\\', backslashes * 2 + 1);
                sb.Append('"');
                backslashes = 0;
            }
            else
            {
                if (backslashes > 0)
                {
                    sb.Append('\\', backslashes);
                    backslashes = 0;
                }
                sb.Append(c);
            }
        }
        if (backslashes > 0)
        {
            sb.Append('\\', backslashes * 2);
        }
        sb.Append('"');
        return sb.ToString();
    }

    internal static void ValidateDirectorySafeForProcess(string root)
    {
        if (string.IsNullOrEmpty(root))
        {
            throw new L153BoundaryViolationException(CodeArgEscapeBlocked, "安装根目录不能为空。");
        }
        for (int i = 0; i < root.Length; i++)
        {
            char c = root[i];
            if (c == '"' || c == '\r' || c == '\n' || char.IsControl(c))
            {
                throw new L153BoundaryViolationException(
                    CodeArgEscapeBlocked, "安装根目录包含引号、换行或控制字符，已阻断进程拼接。");
            }
        }
        AssertNotReparsePoint(root, "baseDir");
    }

    internal static void ValidateArgumentsSafeForProcess(string[] args)
    {
        if (args == null)
        {
            return;
        }
        for (int i = 0; i < args.Length; i++)
        {
            ValidateSingleArgument(args[i]);
        }
    }

    private static void ValidateSingleArgument(string argument)
    {
        if (argument == null)
        {
            throw new L153BoundaryViolationException(CodeArgEscapeBlocked, "启动参数包含空项。");
        }
        if (argument.EndsWith("\\", StringComparison.Ordinal))
        {
            throw new L153BoundaryViolationException(
                CodeArgEscapeBlocked, "启动参数包含尾部反斜杠，存在引号逃逸风险。");
        }
        if (argument.IndexOf("$(", StringComparison.Ordinal) >= 0)
        {
            throw new L153BoundaryViolationException(
                CodeArgEscapeBlocked, "启动参数包含 PowerShell 子表达式元字符。");
        }
        for (int i = 0; i < argument.Length; i++)
        {
            char c = argument[i];
            if (c == '"' || c == '\r' || c == '\n' || char.IsControl(c) ||
                c == ';' || c == '&' || c == '|' || c == '`')
            {
                throw new L153BoundaryViolationException(
                    CodeArgEscapeBlocked, "启动参数包含禁止的引号、控制字符或脚本元字符。");
            }
        }
    }

    internal static bool IsReparsePoint(string path)
    {
        if (string.IsNullOrEmpty(path))
        {
            return false;
        }
        try
        {
            FileAttributes attrs = File.GetAttributes(path);
            return attrs != (FileAttributes)(-1) && (attrs & FileAttributes.ReparsePoint) != 0;
        }
        catch (FileNotFoundException)
        {
            return false;
        }
        catch (DirectoryNotFoundException)
        {
            return false;
        }
    }

    private static void AssertNotReparsePoint(string path, string label)
    {
        if (IsReparsePoint(path))
        {
            throw new L153BoundaryViolationException(
                CodeReparsePointDenied, "关键路径为重解析点/符号链接，已阻断访问：" + label);
        }
    }

    private static void AssertConfinedAndNotReparsePoint(string baseDir, string relativeTarget)
    {
        string resolvedPath;
        try
        {
            resolvedPath = L153PathGuard.ResolveConfinedPath(baseDir, relativeTarget, true);
        }
        catch (L153PathGuardException error)
        {
            if (error.FaultCode == L153PathGuard.FaultOverwriteBlocked)
            {
                return;
            }
            throw new L153BoundaryViolationException(
                CodeReparsePointDenied, "关键路径越界或为重解析点/符号链接，已阻断访问：" + relativeTarget);
        }
        AssertNotReparsePoint(resolvedPath, relativeTarget);
    }

    internal static string ResolveSystemExecutable(string executableName)
    {
        if (string.IsNullOrEmpty(executableName))
        {
            throw new L153BoundaryViolationException(CodeArgEscapeBlocked, "系统可执行文件名为空。");
        }
        if (executableName.IndexOfAny(new char[] { '\\', '/', ':', '"', '\r', '\n', '\0' }) >= 0 ||
            executableName.IndexOf("..", StringComparison.Ordinal) >= 0)
        {
            throw new L153BoundaryViolationException(
                CodeArgEscapeBlocked, "系统可执行文件名包含路径穿越或非法字符：" + executableName);
        }
        if (!string.Equals(executableName, "explorer.exe", StringComparison.OrdinalIgnoreCase))
        {
            throw new L153BoundaryViolationException(
                CodeArgEscapeBlocked, "拒绝解析未在受控白名单中的系统可执行文件：" + executableName);
        }
        string windowsDir = Environment.GetFolderPath(Environment.SpecialFolder.Windows);
        if (string.IsNullOrEmpty(windowsDir) && Environment.OSVersion.Platform == PlatformID.Win32NT)
        {
            throw new L153BoundaryViolationException(CodeArgEscapeBlocked, "无法解析 Windows 系统目录。");
        }
        string resolved = Path.Combine(windowsDir, "explorer.exe");
        AssertNotReparsePoint(resolved, "explorer.exe");
        return resolved;
    }

    internal static void VerifyProcessAndConfigBoundaries(string baseDir, bool verifyP6ComboScript)
    {
        ValidateDirectorySafeForProcess(baseDir);
        string[] relativeTargets = new string[]
        {
            "JFZR.exe",
            "tools",
            Path.Combine("tools", "p6-combo.ps1"),
            "launcher-player-video.xml",
            "launcher-player-video.xml.edit-lock",
            "option.xml",
            "systemconfig.xml",
            "Resource",
            "ser",
            Path.Combine("ser", "runtime"),
            Path.Combine("ser", "runtime", "bin", "java.exe"),
            Path.Combine("ser", "server-source", "build", "server.jar")
        };
        for (int i = 0; i < relativeTargets.Length; i++)
        {
            AssertConfinedAndNotReparsePoint(baseDir, relativeTargets[i]);
        }
        DirectoryInfo parent = Directory.GetParent(baseDir);
        if (parent != null)
        {
            string parentResource = Path.Combine(parent.FullName, "Resource");
            AssertNotReparsePoint(parentResource, "..\\Resource");
        }
        if (verifyP6ComboScript)
        {
            VerifyP6ComboScriptHash(Path.Combine(baseDir, "tools", "p6-combo.ps1"));
        }
    }

    internal static void VerifyP6ComboScriptHash(string scriptPath)
    {
        AssertNotReparsePoint(scriptPath, "tools/p6-combo.ps1");
        if (!File.Exists(scriptPath))
        {
            throw new L153BoundaryViolationException(
                CodeScriptHashMismatch, "启用 P6 组合脚本时缺少 tools/p6-combo.ps1。");
        }
        string actual = ComputeSha256Hex(scriptPath);
        if (!string.Equals(actual, ExpectedP6ComboScriptSha256, StringComparison.OrdinalIgnoreCase))
        {
            throw new L153BoundaryViolationException(
                CodeScriptHashMismatch, "tools/p6-combo.ps1 SHA-256 校验失败，已阻断脚本执行。");
        }
    }

    private static string ComputeSha256Hex(string filePath)
    {
        using (FileStream stream = new FileStream(filePath, FileMode.Open, FileAccess.Read, FileShare.Read))
        using (SHA256 sha = SHA256.Create())
        {
            byte[] hash = sha.ComputeHash(stream);
            StringBuilder sb = new StringBuilder(hash.Length * 2);
            for (int i = 0; i < hash.Length; i++)
            {
                sb.Append(hash[i].ToString("x2"));
            }
            return sb.ToString();
        }
    }

    private static bool HasP6ComboArgument(string[] args)
    {
        if (args == null)
        {
            return false;
        }
        for (int i = 0; i < args.Length; i++)
        {
            if (string.Equals(args[i], "--p6-combo", StringComparison.OrdinalIgnoreCase) ||
                string.Equals(args[i], "--p6-rollback", StringComparison.OrdinalIgnoreCase))
            {
                return true;
            }
        }
        return false;
    }

    internal static void VerifyBeforeLaunch(string baseDir, string[] args)
    {
        ValidateDirectorySafeForProcess(baseDir);
        ValidateArgumentsSafeForProcess(args);
        VerifyProcessAndConfigBoundaries(baseDir, HasP6ComboArgument(args));
    }
}
}
