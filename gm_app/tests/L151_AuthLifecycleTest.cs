// 【模块职责】验证 GM 客户端凭据清零、本地 TTL 失效、401 统一清场与错误脱敏契约。
// 【上游入口与下游输出】用 /main:Kritika.L151_AuthLifecycleTest 单独编译并在本地 127.0.0.1 环回监听运行。
// 【线程模型与不变量】仅使用临时环回端口与注入时钟，不接触真实服务端、存档或磁盘凭据。
// 【安全修改指南（供人类与轻量 AI 阅读）】保持 C# 5 / .NET 4.0 兼容与零告警，断言覆盖清零、TTL、401 与脱敏。
using System;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using Json = System.Collections.Generic.Dictionary<string, object>;

namespace Kritika
{
internal static class L151_AuthLifecycleTest
{
    const string SecretToken = "secret_token_999";
    const string SecretCookie = "secret_cookie_888";
    const string SecretCsrf = "secret_csrf_777";

    sealed class LoopbackServer : IDisposable
    {
        readonly HttpListener listener;
        readonly Thread worker;
        volatile bool running;
        bool disposed;
        int requestCount;
        int logoutCount;
        public readonly Uri Root;
        public int RequestCount
        {
            get { return Interlocked.CompareExchange(ref requestCount, 0, 0); }
        }
        public int LogoutCount
        {
            get { return Interlocked.CompareExchange(ref logoutCount, 0, 0); }
        }
        public volatile int LogoutStatus = 200;
        public volatile int ViewStatus = 200;
        public volatile int GmStatus = 200;
        public volatile int LabStatus = 200;
        public volatile bool AbortLogoutConnection;
        public volatile string LastLogoutMethod;
        public volatile string LastLogoutCsrf;
        public volatile string LastLogoutCookie;

        public void ResetLogoutProbe()
        {
            Interlocked.Exchange(ref logoutCount, 0);
            AbortLogoutConnection = false;
            LastLogoutMethod = null;
            LastLogoutCsrf = null;
            LastLogoutCookie = null;
        }

        public LoopbackServer()
        {
            int port = PickFreePort();
            Root = new Uri("http://127.0.0.1:" + port + "/");
            listener = new HttpListener();
            listener.Prefixes.Add(Root.AbsoluteUri);
            listener.Start();
            running = true;
            worker = new Thread(ServeLoop);
            worker.IsBackground = true;
            worker.Start();
        }

        static int PickFreePort()
        {
            var probe = new TcpListener(IPAddress.Loopback, 0);
            probe.Start();
            int port = ((IPEndPoint)probe.LocalEndpoint).Port;
            probe.Stop();
            return port;
        }

        void ServeLoop()
        {
            while (running)
            {
                HttpListenerContext context;
                try
                {
                    context = listener.GetContext();
                }
                catch (HttpListenerException)
                {
                    break;
                }
                catch (ObjectDisposedException)
                {
                    break;
                }

                HandleRequest(context);
            }
        }

        void HandleRequest(HttpListenerContext context)
        {
            Interlocked.Increment(ref requestCount);
            string path = context.Request.Url.AbsolutePath;
            int status = 200;
            string body = "{\"ok\":true}";

            if (path == "/api/login")
            {
                context.Response.Headers.Add("Set-Cookie", "sid=" + SecretCookie + "; Path=/");
                context.Response.Headers.Add("Set-Cookie", "api_sid=" + SecretCookie + "_api; Path=/api/");
                body = "{\"role\":\"SUPER_ADMIN\",\"csrf\":\"" + SecretCsrf + "\",\"mode\":\"read-write\"}";
            }
            else if (path == "/api/logout")
            {
                Interlocked.Increment(ref logoutCount);
                LastLogoutMethod = context.Request.HttpMethod;
                LastLogoutCsrf = context.Request.Headers["X-P9-CSRF"];
                LastLogoutCookie = context.Request.Headers["Cookie"];
                if (AbortLogoutConnection)
                {
                    context.Response.Abort();
                    return;
                }
                status = LogoutStatus;
            }
            else if (path == "/api/view")
            {
                status = ViewStatus;
                body = "{\"rows\":[{\"online\":1}]}";
            }
            else if (path == "/api/gm")
            {
                status = GmStatus;
                body = "{\"auditId\":42}";
            }
            else if (path == "/api/lab")
            {
                status = LabStatus;
                body = "{\"revision\":1}";
            }

            if (status >= 400)
            {
                context.Response.Headers.Add("X-Leak-Probe", "Authorization: Bearer " + SecretToken);
                body = "Authorization: Bearer " + SecretToken + " Cookie: sid=" + SecretCookie +
                       " X-P9-CSRF: " + SecretCsrf + " at Kritika.GMApp.Call()";
            }

            byte[] bytes = Encoding.UTF8.GetBytes(body);
            context.Response.StatusCode = status;
            context.Response.ContentType = "application/json; charset=utf-8";
            context.Response.ContentLength64 = bytes.Length;
            context.Response.OutputStream.Write(bytes, 0, bytes.Length);
            context.Response.Close();
        }

        public void Dispose()
        {
            if (disposed)
            {
                return;
            }

            disposed = true;
            running = false;
            if (listener.IsListening)
            {
                listener.Stop();
            }

            listener.Close();
            worker.Join(2000);
        }
    }

    static void Check(bool condition, string label)
    {
        if (!condition)
        {
            throw new InvalidOperationException("L151 assertion failed: " + label);
        }
    }

    static int CountActiveCookies(GMApp.Connection connection)
    {
        int active = CountActiveForUri(connection, connection.Root);
        active += CountActiveForUri(connection, new Uri(connection.Root, "api/"));
        return active;
    }

    static int CountActiveForUri(GMApp.Connection connection, Uri uri)
    {
        int active = 0;
        foreach (Cookie item in connection.Cookies.GetCookies(uri))
        {
            if (!item.Expired || !string.IsNullOrEmpty(item.Value))
            {
                active++;
            }
        }

        return active;
    }

    static void AssertCleared(GMApp.Connection connection, string context)
    {
        Check(connection.Csrf == null, context + ": Csrf must be null");
        Check(connection.Role == null, context + ": Role must be null");
        Check(connection.Mode == null, context + ": Mode must be null");
        Check(connection.Stopped, context + ": Stopped must be true");
        Check(!connection.CanWrite && !connection.Practice, context + ": privileges must be cleared");
        Check(CountActiveCookies(connection) == 0, context + ": all cookies must be expired and empty");
    }

    static GMApp.Connection LoginSession(Uri root, Func<DateTime> clock)
    {
        var connection = clock == null ? new GMApp.Connection(root) : new GMApp.Connection(root, clock);
        Json login = connection.Call("login", "user=admin&password=pw");
        connection.Role = (string)login["role"];
        connection.Csrf = (string)login["csrf"];
        connection.Mode = (string)login["mode"];
        Check(connection.Csrf == SecretCsrf, "login should populate Csrf");
        Check(CountActiveCookies(connection) > 0, "login should populate session cookies");
        return connection;
    }

    static void TestClearCredentials(LoopbackServer server)
    {
        GMApp.Connection connection = LoginSession(server.Root, null);
        connection.ClearCredentials();
        AssertCleared(connection, "ClearCredentials");
    }

    static void TestLogoutFailureStillClearsCredentials(LoopbackServer server)
    {
        server.LogoutStatus = 500;
        GMApp.Connection serverFail = LoginSession(server.Root, null);
        GMApp.LogoutConnectionAsync(serverFail);
        AssertCleared(serverFail, "Logout HTTP 500");

        server.LogoutStatus = 200;
        GMApp.Connection unreachable = LoginSession(server.Root, null);
        unreachable.IdleTtl = TimeSpan.FromMilliseconds(1);
        unreachable.LastActivityUtc = DateTime.UtcNow - TimeSpan.FromMinutes(5);
        GMApp.LogoutConnectionAsync(unreachable);
        AssertCleared(unreachable, "Logout expired/failed");
    }

    static void TestIdleTtlExpiration(LoopbackServer server)
    {
        DateTime now = new DateTime(2026, 12, 30, 12, 0, 0, DateTimeKind.Utc);
        GMApp.Connection connection = LoginSession(server.Root, delegate { return now; });
        Check(connection.IdleTtl == TimeSpan.FromMinutes(30), "default idle TTL should be 30m");
        Check(connection.AbsoluteTtl == TimeSpan.FromHours(8), "default absolute TTL should be 8h");

        int unauthorizedCount = 0;
        connection.OnUnauthorized = delegate { Interlocked.Increment(ref unauthorizedCount); };

        now = now.AddMinutes(29);
        Check(!connection.IsExpired(now), "29m should not expire idle TTL");
        connection.Call("view?view=live", null);

        now = now.AddMinutes(30);
        Check(connection.IsExpired(now), "30m idle should expire");
        int countBefore = server.RequestCount;

        bool threwOnCall = false;
        try
        {
            connection.Call("view?view=live", null);
        }
        catch (UnauthorizedAccessException error)
        {
            threwOnCall = true;
            Check(GMApp.Error(error) == GMApp.UnauthorizedMessage, "idle TTL error message");
        }

        Check(threwOnCall, "expired Call must throw UnauthorizedAccessException");
        Check(server.RequestCount == countBefore, "expired Call must not send network request");
        Check(unauthorizedCount == 1, "idle TTL must fire OnUnauthorized once");
        AssertCleared(connection, "Idle TTL expired");

        bool threwOnRequest = false;
        try
        {
            connection.Request("events");
        }
        catch (UnauthorizedAccessException)
        {
            threwOnRequest = true;
        }

        Check(threwOnRequest, "expired Request must throw UnauthorizedAccessException");
        Check(unauthorizedCount == 1, "OnUnauthorized must remain single-fire");
    }

    static void TestAbsoluteTtlExpiration(LoopbackServer server)
    {
        DateTime now = new DateTime(2026, 12, 30, 12, 0, 0, DateTimeKind.Utc);
        GMApp.Connection connection = LoginSession(server.Root, delegate { return now; });
        int unauthorizedCount = 0;
        connection.OnUnauthorized = delegate { Interlocked.Increment(ref unauthorizedCount); };

        now = now.AddHours(7).AddMinutes(55);
        connection.LastActivityUtc = now;
        connection.Call("view?view=live", null);

        now = now.AddMinutes(6);
        Check(connection.IsExpired(now), "8h absolute TTL should expire despite recent activity");
        int countBefore = server.RequestCount;

        bool threw = false;
        try
        {
            connection.Call("view?view=live", null);
        }
        catch (UnauthorizedAccessException)
        {
            threw = true;
        }

        Check(threw, "absolute TTL must throw UnauthorizedAccessException");
        Check(server.RequestCount == countBefore, "absolute TTL must block outbound packet");
        Check(unauthorizedCount == 1, "absolute TTL must trigger OnUnauthorized");
        AssertCleared(connection, "Absolute TTL expired");
    }

    static void TestHttp401AcrossPaths(LoopbackServer server)
    {
        AssertPath401(server, "view?view=live", null, delegate { server.ViewStatus = 401; },
            delegate { server.ViewStatus = 200; });
        AssertPath401(server, "gm", "action=backup", delegate { server.GmStatus = 401; },
            delegate { server.GmStatus = 200; });
        AssertPath401(server, "lab", "revision=0&action=save", delegate { server.LabStatus = 401; },
            delegate { server.LabStatus = 200; });
    }

    static void AssertPath401(LoopbackServer server, string path, string form, Action enable401, Action restore)
    {
        GMApp.Connection connection = LoginSession(server.Root, null);
        int unauthorizedCount = 0;
        connection.OnUnauthorized = delegate { Interlocked.Increment(ref unauthorizedCount); };
        enable401();
        bool caught401 = false;
        try
        {
            connection.Call(path, form);
        }
        catch (WebException error)
        {
            caught401 = true;
            string sanitized = GMApp.Error(error);
            Check(sanitized == GMApp.UnauthorizedMessage, path + ": sanitized 401 text");
            Check(sanitized.StartsWith("凭据", StringComparison.Ordinal), path + ": SSE prefix compatibility");
            AssertNoSecrets(sanitized, path + " 401");
        }
        finally
        {
            restore();
        }

        Check(caught401, path + ": must rethrow WebException on 401");
        Check(unauthorizedCount == 1, path + ": must invoke OnUnauthorized");
        AssertCleared(connection, path + " 401");
    }

    static void TestErrorSanitization(LoopbackServer server)
    {
        var unauth = new UnauthorizedAccessException(
            "Authorization: Bearer " + SecretToken + " Cookie: sid=" + SecretCookie +
            " X-P9-CSRF: " + SecretCsrf + " at Kritika.GMApp.Call()");
        string unauthMsg = GMApp.Error(unauth);
        Check(unauthMsg == GMApp.UnauthorizedMessage, "UnauthorizedAccessException message");
        AssertNoSecrets(unauthMsg, "UnauthorizedAccessException");

        var networkErr = new WebException(
            "Authorization: Bearer " + SecretToken + " Cookie: sid=" + SecretCookie);
        string networkMsg = GMApp.Error(networkErr);
        Check(networkMsg == "连接失败。请核对服务器地址与启动状态。", "network error message");
        AssertNoSecrets(networkMsg, "network WebException");

        int[] statuses = { 400, 401, 403, 429, 500 };
        foreach (int code in statuses)
        {
            AssertHttpErrorSanitized(server, code);
        }
    }

    static void AssertHttpErrorSanitized(LoopbackServer server, int statusCode)
    {
        GMApp.Connection connection = LoginSession(server.Root, null);
        server.ViewStatus = statusCode;
        try
        {
            connection.Call("view?view=live", null);
            Check(false, "expected WebException for HTTP " + statusCode);
        }
        catch (WebException error)
        {
            string message = GMApp.Error(error);
            AssertNoSecrets(message, "HTTP " + statusCode);
        }
        finally
        {
            server.ViewStatus = 200;
        }
    }

    static void AssertNoSecrets(string message, string context)
    {
        string[] forbidden = {
            SecretToken, SecretCookie, SecretCsrf,
            "Authorization", "Bearer", "Cookie", "X-P9-CSRF", "at Kritika.", "Exception"
        };
        foreach (string token in forbidden)
        {
            Check(message.IndexOf(token, StringComparison.OrdinalIgnoreCase) < 0,
                context + ": leaked sensitive substring " + token);
        }
    }

    static void TestIsolatedTransportCompatibility(LoopbackServer server)
    {
        var client = new GMApp.Connection(server.Root);
        Json session = client.Call("login", "user=admin&password=pw");
        client.Role = (string)session["role"];
        client.Csrf = (string)session["csrf"];
        client.Mode = (string)session["mode"];
        Json view = client.Call("view?view=live", null);
        Check(view.ContainsKey("rows"), "IsolatedTransport view compatibility");
        client.Call("logout", "");
    }

    static void TestStoppedDisconnectStillSendsLogout(LoopbackServer server)
    {
        server.LogoutStatus = 200;
        server.ResetLogoutProbe();
        GMApp.Connection ok = LoginSession(server.Root, null);
        int okUnauth = 0;
        ok.OnUnauthorized = delegate { Interlocked.Increment(ref okUnauth); };
        ok.Stopped = true;
        string diagBeforeOk = GmViewDiagnostics.Summary();
        GMApp.LogoutConnectionAsync(ok);
        Check(server.LogoutCount == 1, "Stopped disconnect must send exactly 1 /api/logout");
        Check(server.LastLogoutMethod == "POST", "Stopped disconnect logout must use POST");
        Check(server.LastLogoutCsrf == SecretCsrf, "Stopped disconnect logout must carry X-P9-CSRF");
        Check(server.LastLogoutCookie != null && server.LastLogoutCookie.IndexOf("sid=" + SecretCookie, StringComparison.Ordinal) >= 0,
            "Stopped disconnect logout must carry session Cookie");
        Check(GmViewDiagnostics.Summary() == diagBeforeOk, "normal 200 logout must not increment DisconnectUnconfirmed");
        Check(okUnauth == 0, "normal logout must not fire OnUnauthorized");
        AssertCleared(ok, "Stopped disconnect logout 200");

        AssertStoppedLogoutFailure(server, false, "Stopped disconnect logout 500");
        AssertStoppedLogoutFailure(server, true, "Stopped disconnect logout aborted");

        server.LogoutStatus = 200;
        server.ResetLogoutProbe();
        GMApp.Connection expired = LoginSession(server.Root, null);
        int expiredUnauth = 0;
        expired.OnUnauthorized = delegate { Interlocked.Increment(ref expiredUnauth); };
        expired.Stopped = true;
        expired.IdleTtl = TimeSpan.FromMilliseconds(1);
        expired.LastActivityUtc = DateTime.UtcNow - TimeSpan.FromMinutes(5);
        GMApp.LogoutConnectionAsync(expired);
        Check(server.LogoutCount == 0, "expired session logout must skip network request");
        Check(expiredUnauth == 0, "expired session logout must not fire OnUnauthorized");
        AssertCleared(expired, "Stopped disconnect logout expired");
    }

    static void AssertStoppedLogoutFailure(LoopbackServer server, bool abortConnection, string context)
    {
        server.LogoutStatus = abortConnection ? 200 : 500;
        server.ResetLogoutProbe();
        server.AbortLogoutConnection = abortConnection;
        GMApp.Connection connection = LoginSession(server.Root, null);
        connection.Stopped = true;
        string diagBefore = GmViewDiagnostics.Summary();
        try
        {
            GMApp.LogoutConnectionAsync(connection);
        }
        finally
        {
            server.AbortLogoutConnection = false;
            server.LogoutStatus = 200;
        }
        Check(server.LogoutCount == 1, context + ": must attempt /api/logout once without retry");
        Check(GmViewDiagnostics.Summary() != diagBefore, context + ": failure must record DisconnectUnconfirmed");
        AssertCleared(connection, context);
    }

    static void Main()
    {
        using (var server = new LoopbackServer())
        {
            TestClearCredentials(server);
            TestLogoutFailureStillClearsCredentials(server);
            TestIdleTtlExpiration(server);
            TestAbsoluteTtlExpiration(server);
            TestHttp401AcrossPaths(server);
            TestErrorSanitization(server);
            TestIsolatedTransportCompatibility(server);
            TestStoppedDisconnectStillSendsLogout(server);
        }

        Console.WriteLine("L151 auth lifecycle tests passed: 8/8");
    }
}
}
