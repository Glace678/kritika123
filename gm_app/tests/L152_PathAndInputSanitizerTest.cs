// 【模块职责】回归验证单行命令防注入校验、安全本地路径/父目录防卫与空值安全 JSON 键读取。
// 【上游入口与下游输出】独立编译运行 Main()，覆盖 GmBatchAuditExporter 全部安全边界并输出回执。
// 【线程模型与不变量】纯内存单线程自测，不启动子进程、不读写磁盘、不连接网络。
// 【安全修改指南（供人类与轻量 AI 阅读）】新增安全规则须同步补充正反边界用例；保持零外部依赖与 /warnaserror。
using System;
using System.Collections.Generic;

namespace Kritika
{
internal static class L152_PathAndInputSanitizerTest
{
    private static void Check(bool condition, string label)
    {
        if (!condition)
        {
            throw new InvalidOperationException("ASSERT FAILED: " + label);
        }
    }

    private static void TestSingleLineCommandRejections()
    {
        string error;
        Check(!GmBatchAuditExporter.ValidateSingleLineCommand(null, out error) && error.Length > 0, "null command");
        Check(!GmBatchAuditExporter.ValidateSingleLineCommand("", out error) && error.Length > 0, "empty command");
        Check(!GmBatchAuditExporter.ValidateSingleLineCommand("   ", out error) && error.Length > 0, "whitespace command");
        Check(!GmBatchAuditExporter.ValidateSingleLineCommand("/build list\n/build export", out error) && error.Length > 0, "LF injection");
        Check(!GmBatchAuditExporter.ValidateSingleLineCommand("/build list\r/build export", out error) && error.Length > 0, "CR injection");
        Check(!GmBatchAuditExporter.ValidateSingleLineCommand("/build list\r\n/build export", out error) && error.Length > 0, "CRLF injection");
        Check(!GmBatchAuditExporter.ValidateSingleLineCommand("/build list\n", out error) && error.Length > 0, "trailing LF rejected");
        Check(!GmBatchAuditExporter.ValidateSingleLineCommand("/build list\r\n", out error) && error.Length > 0, "trailing CRLF rejected");
        Check(!GmBatchAuditExporter.ValidateSingleLineCommand("/build list\0extra", out error) && error.Length > 0, "NUL injection");
        Check(!GmBatchAuditExporter.ValidateSingleLineCommand("/build\tlist", out error) && error.Length > 0, "TAB control char");
        Check(!GmBatchAuditExporter.ValidateSingleLineCommand("/build\x1blist", out error) && error.Length > 0, "ESC control char");
        Check(!GmBatchAuditExporter.ValidateSingleLineCommand("/build\x7flist", out error) && error.Length > 0, "DEL control char");
        Check(!GmBatchAuditExporter.ValidateSingleLineCommand("/build list\u2028next", out error) && error.Length > 0, "unicode LS");
        Check(!GmBatchAuditExporter.ValidateSingleLineCommand("/build list\u2029next", out error) && error.Length > 0, "unicode PS");
        string oversized = new string('a', GmBatchAuditExporter.MaxCommandLength + 1);
        Check(!GmBatchAuditExporter.ValidateSingleLineCommand(oversized, out error) && error.Length > 0, "oversized command");
    }

    private static void TestSingleLineCommandAccepted()
    {
        string error;
        Check(GmBatchAuditExporter.ValidateSingleLineCommand("/build list", out error) && error.Length == 0, "basic command");
        Check(GmBatchAuditExporter.ValidateSingleLineCommand("/build show stock", out error) && error.Length == 0, "command with args");
        Check(GmBatchAuditExporter.ValidateSingleLineCommand("/coach 疾风斩 1 70 70 1000 0.2 1.5", out error) && error.Length == 0, "unicode command");
        string boundary = new string('x', GmBatchAuditExporter.MaxCommandLength);
        Check(GmBatchAuditExporter.ValidateSingleLineCommand(boundary, out error) && error.Length == 0, "exact max length");
    }

    private static void TestParentDirectoryGuard()
    {
        string parent;
        Check(!GmBatchAuditExporter.TryGetNonEmptyParentDirectory(null, out parent), "null path parent");
        Check(!GmBatchAuditExporter.TryGetNonEmptyParentDirectory("", out parent), "empty path parent");
        Check(!GmBatchAuditExporter.TryGetNonEmptyParentDirectory("   ", out parent), "whitespace path parent");
        Check(!GmBatchAuditExporter.TryGetNonEmptyParentDirectory("shelf.json", out parent), "bare filename no parent");
        Check(!GmBatchAuditExporter.TryGetNonEmptyParentDirectory(@"C:\", out parent), "windows drive root backslash");
        Check(!GmBatchAuditExporter.TryGetNonEmptyParentDirectory("C:/", out parent), "windows drive root slash");
        Check(!GmBatchAuditExporter.TryGetNonEmptyParentDirectory("C:", out parent), "windows drive bare");
        Check(!GmBatchAuditExporter.TryGetNonEmptyParentDirectory("/", out parent), "posix root");
        Check(!GmBatchAuditExporter.TryGetNonEmptyParentDirectory(@"\\server\share\shelf.json", out parent), "unc backslash parent");
        Check(!GmBatchAuditExporter.TryGetNonEmptyParentDirectory("//server/share/shelf.json", out parent), "unc slash parent");
        Check(!GmBatchAuditExporter.TryGetNonEmptyParentDirectory("../shelf.json", out parent), "traversal parent rejected");
        Check(!GmBatchAuditExporter.TryGetNonEmptyParentDirectory("/tmp/bad\0file.json", out parent), "control char parent");
        Check(GmBatchAuditExporter.TryGetNonEmptyParentDirectory(@"C:\Kritika\owner.sqlite", out parent) && parent == @"C:\Kritika", "windows nested parent");
        Check(GmBatchAuditExporter.TryGetNonEmptyParentDirectory(@"C:\owner.sqlite", out parent) && parent == @"C:\", "windows top-level parent");
        Check(GmBatchAuditExporter.TryGetNonEmptyParentDirectory("/tmp/kritika/owner.sqlite", out parent) && parent == "/tmp/kritika", "posix nested parent");
        Check(GmBatchAuditExporter.TryGetNonEmptyParentDirectory("/owner.sqlite", out parent) && parent == "/", "posix top-level parent");
        Check(GmBatchAuditExporter.TryGetNonEmptyParentDirectory("sub/shelf.json", out parent) && parent == "sub", "relative nested parent");
    }

    private static void TestSafeLocalPathRejections()
    {
        string error;
        Check(!GmBatchAuditExporter.ValidateSafeLocalPath(null, null, out error) && error.Length > 0, "null path");
        Check(!GmBatchAuditExporter.ValidateSafeLocalPath("   ", null, out error) && error.Length > 0, "blank path");
        Check(!GmBatchAuditExporter.ValidateSafeLocalPath("shelf.json", null, out error) && error.Length > 0, "relative without base");
        Check(!GmBatchAuditExporter.ValidateSafeLocalPath(@"C:\", null, out error) && error.Length > 0, "windows root standalone");
        Check(!GmBatchAuditExporter.ValidateSafeLocalPath("/", null, out error) && error.Length > 0, "posix root standalone");
        Check(!GmBatchAuditExporter.ValidateSafeLocalPath(@"\\server\share\owner.sqlite", null, out error) && error.Length > 0, "UNC backslash");
        Check(!GmBatchAuditExporter.ValidateSafeLocalPath("//server/share/owner.sqlite", null, out error) && error.Length > 0, "UNC slash");
        Check(!GmBatchAuditExporter.ValidateSafeLocalPath(@"C:\Kritika\..\secret.txt", @"C:\Kritika", out error) && error.Length > 0, "traversal windows");
        Check(!GmBatchAuditExporter.ValidateSafeLocalPath("../secret.txt", "/tmp/kritika", out error) && error.Length > 0, "traversal relative");
        Check(!GmBatchAuditExporter.ValidateSafeLocalPath(@"C:\Kritika\CON.txt", @"C:\Kritika", out error) && error.Length > 0, "reserved CON");
        Check(!GmBatchAuditExporter.ValidateSafeLocalPath(@"C:\Kritika\nul.json", @"C:\Kritika", out error) && error.Length > 0, "reserved nul");
        Check(!GmBatchAuditExporter.ValidateSafeLocalPath("/tmp/kritika/COM1", "/tmp/kritika", out error) && error.Length > 0, "reserved COM1");
        Check(!GmBatchAuditExporter.ValidateSafeLocalPath("/tmp/kritika/lpt9.log", "/tmp/kritika", out error) && error.Length > 0, "reserved lpt9");
        Check(!GmBatchAuditExporter.ValidateSafeLocalPath(@"C:\Kritika\file.txt:ads", @"C:\Kritika", out error) && error.Length > 0, "ADS colon");
        Check(!GmBatchAuditExporter.ValidateSafeLocalPath(@"C:\Kritika\bad\nfile.txt".Replace(@"\n", "\n"), @"C:\Kritika", out error) && error.Length > 0, "newline in path");
        Check(!GmBatchAuditExporter.ValidateSafeLocalPath(@"C:\Kritika2\owner.sqlite", @"C:\Kritika", out error) && error.Length > 0, "sibling prefix escape");
        Check(!GmBatchAuditExporter.ValidateSafeLocalPath("/tmp/other/owner.sqlite", "/tmp/kritika", out error) && error.Length > 0, "outside base posix");
        Check(!GmBatchAuditExporter.ValidateSafeLocalPath("owner.sqlite", "relative/base", out error) && error.Length > 0, "non-rooted base");
        Check(!GmBatchAuditExporter.ValidateSafeLocalPath(@"C:\", @"C:\", out error) && error.Length > 0, "root path against root base");
        Check(!GmBatchAuditExporter.ValidateSafeLocalPath("/tmp/kritika/a.json", @"C:\Kritika", out error) && error.Length > 0, "mismatched root kind");
    }

    private static void TestSafeLocalPathAccepted()
    {
        string error;
        Check(GmBatchAuditExporter.ValidateSafeLocalPath(@"C:\Kritika\guides\owner.sqlite", null, out error) && error.Length == 0, "windows standalone");
        Check(GmBatchAuditExporter.ValidateSafeLocalPath("/tmp/kritika/owner.sqlite", null, out error) && error.Length == 0, "posix standalone");
        Check(GmBatchAuditExporter.ValidateSafeLocalPath(@"C:\Kritika\guides\owner.sqlite", @"C:\Kritika", out error) && error.Length == 0, "windows inside base");
        Check(GmBatchAuditExporter.ValidateSafeLocalPath(@"c:\kritika\guides\owner.sqlite", @"C:\Kritika", out error) && error.Length == 0, "windows case-insensitive base");
        Check(GmBatchAuditExporter.ValidateSafeLocalPath("guides/owner.sqlite", @"C:\Kritika", out error) && error.Length == 0, "relative inside windows base");
        Check(GmBatchAuditExporter.ValidateSafeLocalPath("shelf.json", "/tmp/kritika", out error) && error.Length == 0, "filename inside posix base");
        Check(GmBatchAuditExporter.ValidateSafeLocalPath("/tmp/kritika/./sub/shelf.json", "/tmp/kritika", out error) && error.Length == 0, "dot segment normalized");
        Check(GmBatchAuditExporter.ValidateSafeLocalPath(@"C:\Kritika\console.log", @"C:\Kritika", out error) && error.Length == 0, "non-reserved console.log");
    }

    private static void TestNullSafeJsonReaders()
    {
        string text;
        bool flag;
        Check(!GmBatchAuditExporter.TryGetRequiredString((IDictionary<string, object>)null, "k", out text), "null obj dict");
        Check(!GmBatchAuditExporter.TryGetRequiredString((IDictionary<string, string>)null, "k", out text), "null str dict");
        Check(!GmBatchAuditExporter.TryGetRequiredBool(null, "ok", out flag), "null bool dict");

        var objMap = new Dictionary<string, object>();
        objMap["empty"] = "";
        objMap["blank"] = "   ";
        objMap["nullVal"] = null;
        objMap["num"] = 42;
        objMap["ok"] = true;
        objMap["error"] = "invalid command";
        Check(!GmBatchAuditExporter.TryGetRequiredString(objMap, null, out text), "null key");
        Check(!GmBatchAuditExporter.TryGetRequiredString(objMap, "missing", out text), "missing key");
        Check(!GmBatchAuditExporter.TryGetRequiredString(objMap, "empty", out text), "empty string val");
        Check(!GmBatchAuditExporter.TryGetRequiredString(objMap, "blank", out text), "blank string val");
        Check(!GmBatchAuditExporter.TryGetRequiredString(objMap, "nullVal", out text), "null val");
        Check(!GmBatchAuditExporter.TryGetRequiredString(objMap, "num", out text), "non-string val");
        Check(GmBatchAuditExporter.TryGetRequiredString(objMap, "error", out text) && text == "invalid command", "valid obj string");
        Check(GmBatchAuditExporter.TryGetRequiredBool(objMap, "ok", out flag) && flag, "valid bool true");
        Check(!GmBatchAuditExporter.TryGetRequiredBool(objMap, "num", out flag), "non-bool val");
        Check(!GmBatchAuditExporter.TryGetRequiredBool(objMap, "missing", out flag), "missing bool val");

        var strMap = new Dictionary<string, string>();
        strMap["serverJar"] = @"C:\Kritika\server.jar";
        strMap["blank"] = " ";
        Check(GmBatchAuditExporter.TryGetRequiredString(strMap, "serverJar", out text) && text == @"C:\Kritika\server.jar", "valid str dict");
        Check(!GmBatchAuditExporter.TryGetRequiredString(strMap, "blank", out text), "blank str dict");
        Check(!GmBatchAuditExporter.TryGetRequiredString(strMap, "missing", out text), "missing str dict");
    }

    private static void Main()
    {
        TestSingleLineCommandRejections();
        TestSingleLineCommandAccepted();
        TestParentDirectoryGuard();
        TestSafeLocalPathRejections();
        TestSafeLocalPathAccepted();
        TestNullSafeJsonReaders();
        Console.WriteLine("L152_PathAndInputSanitizerTest: ALL PASSED");
    }
}
}
