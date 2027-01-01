// 【模块职责】验证客户端只读安全锁、公平性页默认操作与严格证书校验 HTTPS 策略；不创建窗口或联网。
// 【上游入口与下游输出】用 /main:Kritika.L151_ReadOnlyAndTlsPolicyTest 与 KritikaGM 源码同编运行并返回回执。
// 【线程模型与不变量】纯内存断言与 ParseServer 校验；严禁设置宽松 ServerCertificateValidationCallback。
// 【安全修改指南（供人类与轻量 AI 阅读）】新增协议或安全锁规则须同步补全白名单与拒绝矩阵用例。
using System;
using System.Net;

namespace Kritika
{
internal static class L151_ReadOnlyAndTlsPolicyTest
{
    private static void Check(bool condition, string label)
    {
        if (!condition)
        {
            throw new InvalidOperationException(label);
        }
    }

    private static void CheckParseAccepted(string raw, string expectedScheme, string expectedHost, int expectedPort)
    {
        Uri parsed = GMApp.ParseServer(raw);
        Check(parsed.Scheme == expectedScheme, "scheme mismatch: " + raw);
        Check(parsed.Host == expectedHost, "host mismatch: " + raw);
        Check(parsed.Port == expectedPort, "port mismatch: " + raw);
    }

    private static void CheckParseRejected(string raw, string label)
    {
        bool rejected = false;
        try
        {
            GMApp.ParseServer(raw);
        }
        catch (FormatException)
        {
            rejected = true;
        }
        Check(rejected, "expected FormatException: " + label);
    }

    private static void VerifyReadOnlyLockPolicy()
    {
        var admin = new GMApp.Connection(GMApp.ParseServer("http://127.0.0.1:28080/"));
        admin.Role = "SUPER_ADMIN";
        admin.Mode = "read-write";
        Check(admin.ServerCanWrite && admin.CanWrite, "SUPER_ADMIN read-write initially writable");

        string reason;
        Check(!GMApp.ShouldBlockWrite(admin, out reason) && reason == null, "unlocked admin allowed");

        admin.ClientReadOnlyLock = true;
        Check(admin.ServerCanWrite && !admin.CanWrite, "SUPER_ADMIN locked must block CanWrite");
        Check(GMApp.ShouldBlockWrite(admin, out reason), "locked admin must be blocked");
        Check(reason != null && reason.Contains("客户端只读安全锁"), "lock prompt required");

        admin.ClientReadOnlyLock = false;
        Check(admin.CanWrite, "unlocking restores CanWrite");

        var op = new GMApp.Connection(GMApp.ParseServer("https://192.168.1.10:28443/"));
        op.Role = "GM_OPERATOR";
        op.Mode = "read-write";
        Check(op.CanWrite, "GM_OPERATOR read-write writable");
        op.ClientReadOnlyLock = true;
        Check(!op.CanWrite, "GM_OPERATOR locked must block CanWrite");

        var viewer = new GMApp.Connection(GMApp.ParseServer("http://127.0.0.1:28080/"));
        viewer.Role = "VIEWER";
        viewer.Mode = "read-write";
        Check(!viewer.CanWrite, "VIEWER never writable");
        viewer.ClientReadOnlyLock = false;
        Check(!viewer.CanWrite, "VIEWER remains read-only when unlocked");

        var serverReadOnly = new GMApp.Connection(GMApp.ParseServer("http://127.0.0.1:28080/"));
        serverReadOnly.Role = "SUPER_ADMIN";
        serverReadOnly.Mode = "read-only";
        Check(!serverReadOnly.CanWrite, "server read-only mode never writable");
    }

    private static void VerifyParseServerMatrix()
    {
        CheckParseAccepted("http://127.0.0.1:28080/", "http", "127.0.0.1", 28080);
        CheckParseAccepted("https://192.168.1.10:28443/", "https", "192.168.1.10", 28443);
        CheckParseAccepted("https://10.0.0.5:8443/", "https", "10.0.0.5", 8443);
        CheckParseAccepted("https://172.16.0.1:8443/", "https", "172.16.0.1", 8443);
        CheckParseAccepted("https://localhost:28443/", "https", "localhost", 28443);

        CheckParseRejected("https://example.com:8443/", "public domain");
        CheckParseRejected("https://8.8.8.8:8443/", "public ipv4");
        CheckParseRejected("https://172.32.0.1:8443/", "out-of-range 172.32");
        CheckParseRejected("ftp://127.0.0.1:28080/", "disallowed ftp scheme");
        CheckParseRejected("https://user:pass@192.168.1.10:28443/", "userinfo present");
        CheckParseRejected("https://192.168.1.10:443/", "privileged port 443");
        CheckParseRejected("http://127.0.0.1:80/", "privileged port 80");
        CheckParseRejected("https://192.168.1.10:28443/api", "non-root path");
        CheckParseRejected("https://192.168.1.10:28443/?token=1", "query string present");
        CheckParseRejected("https://192.168.1.10:28443/#section", "fragment present");
        CheckParseRejected("", "empty string");
        CheckParseRejected(null, "null input");
    }

    private static void VerifyTlsAndDefaultOperationPolicy()
    {
        GMApp.Connection.EnsureTlsPolicy();
        SecurityProtocolType tls12 = (SecurityProtocolType)3072;
        Check((ServicePointManager.SecurityProtocol & tls12) == tls12, "TLS 1.2 must be enabled");
        Check((ServicePointManager.SecurityProtocol & SecurityProtocolType.Tls) == 0,
            "TLS 1.0 must be disabled");
        Check((ServicePointManager.SecurityProtocol & SecurityProtocolType.Ssl3) == 0,
            "SSL 3.0 must be disabled");
        Check(ServicePointManager.SecurityProtocol == tls12,
            "SecurityProtocol must be restricted strictly to TLS 1.2");
        Check(ServicePointManager.ServerCertificateValidationCallback == null,
            "permissive certificate callback is forbidden");

        Check(GMApp.ResolveDefaultGmOperation(3, "SUPER_ADMIN") != 6,
            "fairplay tab must not default to ban for SUPER_ADMIN");
        Check(GMApp.ResolveDefaultGmOperation(3, "GM_OPERATOR") != 6,
            "fairplay tab must not default to ban for GM_OPERATOR");
        Check(GMApp.ResolveDefaultGmOperation(9, "SUPER_ADMIN") == 6,
            "bans tab keeps ban default");
    }

    private static void Main()
    {
        VerifyReadOnlyLockPolicy();
        VerifyParseServerMatrix();
        VerifyTlsAndDefaultOperationPolicy();
        Console.WriteLine("L151 read-only lock, strict TLS 1.2, ParseServer matrix, and fairplay default checks passed.");
    }
}
}
