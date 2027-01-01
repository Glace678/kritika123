// 【模块职责】本机授权连接、断开与错误处理。
// 【上游入口与下游输出】窗口事件驱动 Connection 向授权服务 api/ 发请求，结果回传界面。
// 【线程模型与不变量】UI 更新与后台请求分离，旧连接流不能当作当前响应；不写真实存档。
// 【安全修改指南（供人类与轻量 AI 阅读）】改传输约定须用 IsolatedTransport 夹具复核，不连接真实账户。
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Json = System.Collections.Generic.Dictionary<string, object>;

namespace Kritika
{
internal sealed class CircuitOpenException : WebException
{
    internal CircuitOpenException(string message) : base(message, WebExceptionStatus.RequestCanceled) { }
}
internal sealed partial class GMApp
{
    internal const string UnauthorizedMessage = "凭据无效或会话已过期，已自动清除本地会话。";

    internal sealed class Connection
    {
        public static readonly TimeSpan DefaultIdleTtl = TimeSpan.FromMinutes(30);
        public static readonly TimeSpan DefaultAbsoluteTtl = TimeSpan.FromHours(8);

        readonly object credentialLock = new object();
        int unauthorizedNotified;


        internal const int ViewTimeoutMs = 2500, EventStreamTimeoutMs = 8000, ReadBudgetMs = 2800;
        internal const int RetryBackoffBaseMs = 120, RetryBackoffJitterMs = 61, MinRetryTimeoutMs = 250;
        internal const int CircuitFailureThreshold = 3, CircuitOpenDurationMs = 5000;
        public readonly Uri Root;
        public readonly CookieContainer Cookies = new CookieContainer();
        public volatile HttpWebRequest Stream;
        public volatile bool Stopped;
        public volatile bool ClientReadOnlyLock;
        public string Role, Csrf, Mode;
        static Connection()
        {
            EnsureTlsPolicy();
        }
        internal static void EnsureTlsPolicy()
        {
            ServicePointManager.SecurityProtocol = (SecurityProtocolType)3072 | SecurityProtocolType.Tls;
        }

        public DateTime IssuedUtc;
        public DateTime LastActivityUtc;
        public TimeSpan IdleTtl = DefaultIdleTtl;
        public TimeSpan AbsoluteTtl = DefaultAbsoluteTtl;
        public Func<DateTime> UtcNow;
        public Action OnUnauthorized;

        private HttpWebRequest activeViewRequest;
        private int viewSequence, consecutiveFailures;
        private readonly object breakerLock = new object();
        private readonly int circuitOpenDurationMs;
        private long circuitOpenUntilMs;
        private bool halfOpenProbeInFlight;
        public bool Practice
        {
            get {
                return Role == "SUPER_ADMIN" && Mode == "isolated-fixture";
            }
        }
        public bool ServerCanWrite
        {
            get {
                return (Role == "SUPER_ADMIN" || Role == "GM_OPERATOR") && Mode == "read-write";
            }
        }
        public bool CanWrite
        {
            get {
                return !ClientReadOnlyLock && ServerCanWrite;
            }
        }
        public Connection(Uri root)
            : this(root, null, CircuitOpenDurationMs)
        {
        }
        public Connection(Uri root, Func<DateTime> utcNow)
            : this(root, utcNow, CircuitOpenDurationMs)
        {
        }
        internal Connection(Uri root, int openDurationMs)
            : this(root, null, openDurationMs)
        {
        }
        internal Connection(Uri root, Func<DateTime> utcNow, int openDurationMs)
        {
            Root = root;
            circuitOpenDurationMs = openDurationMs;
            UtcNow = utcNow ?? DefaultUtcNow;
            DateTime now = CurrentUtc();
            IssuedUtc = now;
            LastActivityUtc = now;
        }
        static DateTime DefaultUtcNow()
        {
            return DateTime.UtcNow;
        }
        DateTime CurrentUtc()
        {
            Func<DateTime> clock = UtcNow;
            return clock != null ? clock() : DateTime.UtcNow;
        }
        public bool IsExpired(DateTime utcNow)
        {
            bool idleExpired = IdleTtl > TimeSpan.Zero && (utcNow - LastActivityUtc) >= IdleTtl;
            bool absoluteExpired = AbsoluteTtl > TimeSpan.Zero && (utcNow - IssuedUtc) >= AbsoluteTtl;
            return idleExpired || absoluteExpired;
        }
        public void ClearCredentials()
        {
            lock (credentialLock)
            {
                Stopped = true;
                Csrf = null;
                Role = null;
                Mode = null;
                ExpireCookies(Root);
                ExpireCookies(new Uri(Root, "api/"));
            }
        }
        void ExpireCookies(Uri uri)
        {
            if (uri == null)
            {
                return;
            }

            CookieCollection items = Cookies.GetCookies(uri);
            foreach (Cookie item in items)
            {
                item.Value = string.Empty;
                item.Expired = true;
            }
        }
        bool HasActiveCookies()
        {
            return HasActiveCookies(Root) || (Root != null && HasActiveCookies(new Uri(Root, "api/")));
        }
        bool HasActiveCookies(Uri uri)
        {
            if (uri == null)
            {
                return false;
            }

            foreach (Cookie item in Cookies.GetCookies(uri))
            {
                if (!item.Expired && !string.IsNullOrEmpty(item.Value))
                {
                    return true;
                }
            }

            return false;
        }
        void HandleUnauthorized()
        {
            ClearCredentials();
            if (Interlocked.Exchange(ref unauthorizedNotified, 1) != 0)
            {
                return;
            }

            Action callback = OnUnauthorized;
            if (callback != null)
            {
                callback();
            }
        }
        void EnsureNotExpired()
        {
            if (IsExpired(CurrentUtc()))
            {
                HandleUnauthorized();
                throw new UnauthorizedAccessException(UnauthorizedMessage);
            }
        }
        static bool IsUnauthorizedResponse(WebException error)
        {
            var response = error.Response as HttpWebResponse;
            return response != null && (int)response.StatusCode == 401;
        }
        public HttpWebRequest Request(string suffix)
        {
            EnsureNotExpired();
            return CreateRequest(suffix, IsEventStream(suffix) ? EventStreamTimeoutMs : ViewTimeoutMs);
        }
        static bool IsEventStream(string suffix) { return string.Equals(suffix, "events", StringComparison.Ordinal); }
        static bool IsViewPath(string path) { return path != null && path.StartsWith("view?", StringComparison.Ordinal); }
        static long NowMs() { return (long)(Stopwatch.GetTimestamp() * 1000.0 / Stopwatch.Frequency); }
        HttpWebRequest CreateRequest(string suffix, int timeoutMs)
        {
            var request = (HttpWebRequest)WebRequest.Create(new Uri(Root, "api/" + suffix));
            request.Proxy = null;
            request.AllowAutoRedirect = false;
            request.Timeout = request.ReadWriteTimeout = timeoutMs;
            request.CookieContainer = Cookies;
            request.ServicePoint.ConnectionLimit = 6;
            return request;
        }
        internal void AbortActiveView()
        {
            Interlocked.Increment(ref viewSequence);
            var previous = Interlocked.Exchange(ref activeViewRequest, null);
            if (previous != null) previous.Abort();
        }
        internal void SendLogout()
        {
            if (IsExpired(CurrentUtc()) || (Csrf == null && !HasActiveCookies()))
            {
                return;
            }

            var request = CreateRequest("logout", ViewTimeoutMs);
            WriteFormBody(request, "");
            using (request.GetResponse())
            {
            }
        }
        public Json Call(string path, string form)
        {
            EnsureNotExpired();
            bool isView = IsViewPath(path), canRetry = form == null && !IsEventStream(path);
            int myViewSeq = isView ? Interlocked.Increment(ref viewSequence) : 0;
            bool isProbe = EnterCircuit();
            long startMs = NowMs();
            int timeoutMs = ViewTimeoutMs;
            for (int attempt = 0; attempt < 2; attempt++)
            {
                try
                {
                    var result = ExecuteAttempt(path, form, timeoutMs, isView, myViewSeq);
                    FinishCircuit(isProbe, 1);
                    return result;
                }
                catch (WebException error)
                {
                    if (IsUnauthorizedResponse(error))
                    {
                        FinishCircuit(isProbe, 1);
                        HandleUnauthorized();
                        throw;
                    }
                    if (IsCancelledByCaller(error, isView, myViewSeq)) { FinishCircuit(isProbe, 0); throw; }
                    if (IsClientHttpError(error)) { FinishCircuit(isProbe, 1); throw; }
                    if (TryPrepareRetry(error, canRetry, attempt, startMs, out timeoutMs)) continue;
                    FinishCircuit(isProbe, -1);
                    throw;
                }
                catch (Exception error)
                {
                    if (IsCancelledByCaller(error, isView, myViewSeq)) { FinishCircuit(isProbe, 0); throw; }
                    if (IsClientHttpError(error)) { FinishCircuit(isProbe, 1); throw; }
                    if (TryPrepareRetry(error, canRetry, attempt, startMs, out timeoutMs)) continue;
                    FinishCircuit(isProbe, -1);
                    throw;
                }
            }
            throw new InvalidOperationException("Unreachable retry loop exit.");
        }
        Json ExecuteAttempt(string path, string form, int timeoutMs, bool isView, int myViewSeq)
        {
            if (Stopped || (isView && Interlocked.CompareExchange(ref viewSequence, 0, 0) != myViewSeq))
                throw new WebException("只读视图请求已被新请求替代。", WebExceptionStatus.RequestCanceled);
            var request = CreateRequest(path, timeoutMs);
            if (isView)
            {
                var previous = Interlocked.Exchange(ref activeViewRequest, request);
                if (previous != null && !ReferenceEquals(previous, request)) previous.Abort();
            }
            try
            {
                WriteFormBody(request, form);
                using (var reply = request.GetResponse())
                {
                    LastActivityUtc = CurrentUtc();
                    using (var responseReader = new StreamReader(reply.GetResponseStream(), Encoding.UTF8))
                        return Decode(responseReader.ReadToEnd());
                }
            }
            finally
            {
                if (isView) Interlocked.CompareExchange(ref activeViewRequest, null, request);
            }
        }
        void WriteFormBody(HttpWebRequest request, string form)
        {
            if (form == null) return;
            request.Method = "POST";
            request.ContentType = "application/x-www-form-urlencoded";
            string csrf = Csrf;
            if (csrf != null)
            {
                request.Headers.Add("X-P9-CSRF", csrf);
            }
            var payload = Encoding.UTF8.GetBytes(form);
            request.ContentLength = payload.Length;
            using (Stream uploadStream = request.GetRequestStream())
                uploadStream.Write(payload, 0, payload.Length);
        }
        bool TryPrepareRetry(Exception error, bool canRetry, int attempt, long startMs, out int nextTimeoutMs)
        {
            nextTimeoutMs = 0;
            if (!canRetry || attempt > 0 || Stopped || (!(error is WebException) && !(error is IOException)))
                return false;
            int backoffMs = RetryBackoffBaseMs + (int)(NowMs() % RetryBackoffJitterMs);
            if (ReadBudgetMs - (int)(NowMs() - startMs) - backoffMs < MinRetryTimeoutMs)
                return false;
            var web = error as WebException;
            if (web != null && web.Response != null) web.Response.Close();
            Thread.Sleep(backoffMs);
            nextTimeoutMs = Math.Max(100, Math.Min(ViewTimeoutMs, ReadBudgetMs - (int)(NowMs() - startMs)));
            return true;
        }
        bool IsCancelledByCaller(Exception error, bool isView, int myViewSeq)
        {
            if (isView && Interlocked.CompareExchange(ref viewSequence, 0, 0) != myViewSeq) return true;
            var web = error as WebException;
            return web != null && web.Status == WebExceptionStatus.RequestCanceled;
        }
        static bool IsClientHttpError(Exception error)
        {
            var web = error as WebException;
            var response = web != null ? web.Response as HttpWebResponse : null;
            if (response == null) return false;
            int code = (int)response.StatusCode;
            return code >= 400 && code < 500;
        }
        bool EnterCircuit()
        {
            lock (breakerLock)
            {
                if (circuitOpenUntilMs == 0) return false;
                if (NowMs() < circuitOpenUntilMs || halfOpenProbeInFlight)
                    throw new CircuitOpenException("服务连续超时，已触发熔断保护，请稍后重试。");
                halfOpenProbeInFlight = true;
                return true;
            }
        }
        void FinishCircuit(bool isProbe, int outcome)
        {
            lock (breakerLock)
            {
                if (isProbe) halfOpenProbeInFlight = false;
                if (outcome > 0) { consecutiveFailures = 0; circuitOpenUntilMs = 0; return; }
                if (outcome == 0) return;
                if (isProbe || ++consecutiveFailures >= CircuitFailureThreshold)
                    circuitOpenUntilMs = NowMs() + circuitOpenDurationMs;
            }
        }
    }
    static Json Decode(string json)
    {
        return new JavaScriptSerializer().Deserialize<Json>(json);
    }
    static string Url(string value)
    {
        return Uri.EscapeDataString(value ?? "");
    }
    static bool IsAllowedHost(string host)
    {
        if (host == "127.0.0.1" || host == "localhost")
        {
            return true;
        }

        IPAddress ip;
        if (!IPAddress.TryParse(host, out ip) ||
            ip.AddressFamily != System.Net.Sockets.AddressFamily.InterNetwork)
        {
            return false;
        }

        byte[] octets = ip.GetAddressBytes();
        return octets[0] == 10 || (octets[0] == 192 && octets[1] == 168) ||
               (octets[0] == 172 && octets[1] >= 16 && octets[1] <= 31);
    }
    internal static Uri ParseServer(string input)
    {
        Uri endpoint;
        if (!Uri.TryCreate((input ?? "").Trim(), UriKind.Absolute, out endpoint) ||
            (endpoint.Scheme != "http" && endpoint.Scheme != "https") ||
            !IsAllowedHost(endpoint.Host) || endpoint.Port < 1024 || endpoint.UserInfo != "" ||
            endpoint.PathAndQuery != "/" || endpoint.Fragment != "")
        {
            throw new FormatException("仅接受本机或局域网 http/https 地址（如 http://127.0.0.1:28080/ 或 https://192.168.x.x:28443/）");
        }

        return endpoint;
    }
    void Post(int id, Action callback)
    {
        if (quitting || IsDisposed)
        {
            return;
        }

        try
        {
            BeginInvoke((Action)delegate {
                if (!quitting && generation == id)
                {
                    callback();
                }
            });
        }
        catch (InvalidOperationException)
        {
            GmViewDiagnostics.CallbackUnavailable();
        }
    }
    internal static string Error(Exception error)
    {
        if (error is UnauthorizedAccessException)
        {
            return UnauthorizedMessage;
        }


        if (error is CircuitOpenException)
        {
            return error.Message;
        }
        var web = error as WebException;
        if (web == null || web.Response == null)
        {
            if (web != null && web.Status == WebExceptionStatus.Timeout)
            {
                return "请求超时，请检查服务响应或稍后重试。";
            }
            return "连接失败。请核对服务器地址与启动状态。";
        }

        var response = web.Response as HttpWebResponse;
        if (response == null)
        {
            return "连接失败。请核对服务器地址与启动状态。";
        }

        using (response)
        {
            int statusCode = (int)response.StatusCode;
            if (statusCode == 403)
            {
                return "当前身份或模式无权执行此操作。";
            }

            if (statusCode == 401)
            {
                return UnauthorizedMessage;
            }

            if (statusCode == 400)
            {
                return "参数校验未通过，请核对输入范围。";
            }

            if (statusCode == 429)
            {
                return "请求频繁，请稍后重试。";
            }

            return "HTTP " + statusCode;
        }
    }
    void Link()
    {
        if (active != null)
        {
            Disconnect();
            return;
        }
        Connection connection;
        try
        {
            connection = new Connection(ParseServer(server.Text));
        }
        catch (FormatException error)
        {
            info.Text = error.Message;
            return;
        }
        int id = ++generation;
        connection.OnUnauthorized = delegate
        {
            Post(id, delegate
            {
                Disconnect(UnauthorizedMessage, false);
            });
        };
        login.Enabled = false;
        string form = "user=" + Url(user.Text) + "&password=" + Url(password.Text);
        password.Clear();
        ThreadPool.QueueUserWorkItem(delegate
        {
            AuthenticateAsync(connection, id, form);
        });
    }
    void AuthenticateAsync(Connection connection, int id, string form)
    {
        try
        {
            var result = connection.Call("login", form);
            connection.Role = (string)result["role"];
            connection.Csrf = (string)result["csrf"];
            connection.Mode = (string)result["mode"];
            Post(id, delegate
            {
                ApplyLoginSuccess(connection, id);
            });
        }
        catch (Exception error)
        {
            connection.ClearCredentials();
            string msg = Error(error);
            Post(id, delegate
            {
                login.Enabled = true;
                info.Text = msg;
            });
        }
    }
    void ApplyLoginSuccess(Connection connection, int id)
    {
        connection.ClientReadOnlyLock = clientReadOnlyLock;
        active = connection;
        lab.Visible = connection.Practice;
        lab.Enabled = true;
        SyncWriteButtons();
        login.Enabled = refresh.Enabled = true;
        login.Text = "退出";
        AcceptButton = refresh;
        user.Enabled = server.Enabled = password.Enabled = false;
        for (int tabIndex = 0; tabIndex < tabs.Length; tabIndex++)
        {
            tabs[tabIndex].Enabled = connection.Role != "VIEWER" || tabIndex == 0 ||
                                     tabIndex == 4 || tabIndex == 5 || tabIndex == 8;
        }

        SelectTab(0);
        ThreadPool.QueueUserWorkItem(delegate
        {
            Listen(connection, id);
        });
    }
    void Disconnect()
    {
        Disconnect("已断开", true);
    }
    void Disconnect(string statusText, bool notifyServer)
    {
        ++generation;
        var connection = active;
        active = null;
        if (connection != null)
        {
            connection.OnUnauthorized = null;
            connection.Stopped = true;
            var eventStream = connection.Stream;
            if (eventStream != null)
            {
                eventStream.Abort();
            }
            connection.AbortActiveView();

            if (notifyServer)
            {
                ThreadPool.QueueUserWorkItem(delegate
                {
                    LogoutConnectionAsync(connection);
                });
            }
            else
            {
                connection.ClearCredentials();
            }
        }

        ResetDisconnectedUi(statusText);
    }
    internal static void LogoutConnectionAsync(Connection connection)
    {
        try
        {
            connection.SendLogout();
        }
        catch (WebException error)
        {
            GmViewDiagnostics.DisconnectUnconfirmed();
            Error(error);
        }
        catch (Exception)
        {
            GmViewDiagnostics.DisconnectUnconfirmed();
        }
        finally
        {
            connection.ClearCredentials();
        }
    }
    void ResetDisconnectedUi(string statusText)
    {
        login.Enabled = user.Enabled = password.Enabled = server.Enabled = true;
        login.Text = "连接";
        AcceptButton = login;
        foreach (var tabButton in tabs)
        {
            tabButton.Enabled = false;
        }

        lab.Visible = gmBtn.Visible = backupBtn.Visible = false;
        lab.Enabled = gmBtn.Enabled = backupBtn.Enabled = false;
        info.Text = statusText;
        refresh.Enabled = false;
        grid.Columns.Clear();
        live.Clear();
    }
}
}
