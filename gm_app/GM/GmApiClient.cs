// 【模块职责】本机授权连接、断开与错误处理。
// 【上游入口与下游输出】窗口事件驱动 Connection 向授权服务 api/ 发请求，结果回传界面。
// 【线程模型与不变量】UI 更新与后台请求分离，旧连接流不能当作当前响应；不写真实存档。
// 【安全修改指南（供人类与轻量 AI 阅读）】改传输约定须用 IsolatedTransport 夹具复核，不连接真实账户。
using System;
using System.Collections;
using System.Collections.Generic;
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
internal sealed partial class GMApp
{

    internal sealed class Connection
    {
        public readonly Uri Root;
        public readonly CookieContainer Cookies = new CookieContainer();
        public volatile HttpWebRequest Stream;
        public volatile bool Stopped;
        public string Role, Csrf, Mode;
        public bool Practice
        {
            get {
                return Role == "SUPER_ADMIN" && Mode == "isolated-fixture";
            }
        }
        public bool CanWrite
        {
            get {
                return (Role == "SUPER_ADMIN" || Role == "GM_OPERATOR") && Mode == "read-write";
            }
        }
        public Connection(Uri root)
        {
            Root = root;
        }
        public HttpWebRequest Request(string suffix)
        {
            var request = (HttpWebRequest)WebRequest.Create(new Uri(Root, "api/" + suffix));
            request.Proxy = null;
            request.AllowAutoRedirect = false;
            request.Timeout = request.ReadWriteTimeout = 8000;
            request.CookieContainer = Cookies;
            request.ServicePoint.ConnectionLimit = 6;
            return request;
        }
        public Json Call(string path, string form)
        {
            var request = Request(path);
            if (form != null)
            {
                request.Method = "POST";
                request.ContentType = "application/x-www-form-urlencoded";
                if (Csrf != null)
                {
                    request.Headers.Add("X-P9-CSRF", Csrf);
                }

                var payload = Encoding.UTF8.GetBytes(form);
                request.ContentLength = payload.Length;
                using (Stream uploadStream = request.GetRequestStream())
                {
                    uploadStream.Write(payload, 0, payload.Length);
                }
            }
            using (var reply = request.GetResponse())
            {
                using (var responseReader = new StreamReader(reply.GetResponseStream(), Encoding.UTF8))
                {
                    return Decode(responseReader.ReadToEnd());
                }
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
    static Uri ParseServer(string input)
    {
        Uri endpoint;
        if (!Uri.TryCreate(input.Trim(), UriKind.Absolute, out endpoint) || endpoint.Scheme != "http" ||
            !IsAllowedHost(endpoint.Host) || endpoint.Port < 1024 || endpoint.UserInfo != "" ||
            endpoint.PathAndQuery != "/" || endpoint.Fragment != "")
        {
            throw new FormatException("仅接受本机或局域网地址（如 http://127.0.0.1:28080/ 或 192.168.x.x）");
        }

        return endpoint;
    }
    void LoadBookmarks()
    {
        try
        {
            if (File.Exists(bookmarks))
            {
                foreach (var address in File.ReadAllLines(bookmarks))
                {
                    if (server.Items.Count < 32)
                    {
                        server.Items.Add(ParseServer(address).AbsoluteUri);
                    }
                }
            }
        }
        catch (Exception)
        {
            info.Text = "地址收藏加载失败，仍可直接输入服务器地址。";
        }
    }
    void SaveBookmark()
    {
        try
        {
            string addr = ParseServer(server.Text).AbsoluteUri;
            if (!server.Items.Contains(addr) && server.Items.Count < 32)
            {
                server.Items.Add(addr);
            }

            var list = new List<string>();
            foreach (string address in server.Items)
            {
                list.Add(address);
            }

            Directory.CreateDirectory(Path.GetDirectoryName(bookmarks));
            File.WriteAllLines(bookmarks, list);
            info.Text = "已保存服务器地址";
        }
        catch (Exception)
        {
            info.Text = "无法收藏：请检查本机或局域网地址格式。";
        }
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
    static string Error(Exception error)
    {
        var web = error as WebException;
        if (web == null || web.Response == null)
        {
            return "连接失败。请核对服务器地址与启动状态。";
        }

        using (var response = (HttpWebResponse)web.Response)
        {
            if ((int)response.StatusCode == 403)
            {
                return "当前身份或模式无权执行此操作。";
            }

            if ((int)response.StatusCode == 401)
            {
                return "凭据无效或会话已过期。";
            }

            if ((int)response.StatusCode == 400)
            {
                return "参数校验未通过，请核对输入范围。";
            }

            if ((int)response.StatusCode == 429)
            {
                return "请求频繁，请稍后重试。";
            }

            return "HTTP " + (int)response.StatusCode;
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
        login.Enabled = false;
        string form = "user=" + Url(user.Text) + "&password=" + Url(password.Text);
        password.Clear();
        ThreadPool.QueueUserWorkItem(delegate {
            try
            {
                var result = connection.Call("login", form);
                connection.Role = (string)result["role"];
                connection.Csrf = (string)result["csrf"];
                connection.Mode = (string)result["mode"];
                Post(id, delegate {
                    active = connection;
                    lab.Visible = connection.Practice;
                    lab.Enabled = true;
                    gmBtn.Visible = connection.CanWrite;
                    gmBtn.Enabled = connection.CanWrite;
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
                });
            }
            catch (Exception error)
            {
                string msg = Error(error);
                Post(id, delegate {
                    login.Enabled = true;
                    info.Text = msg;
                });
            }
        });
    }
    void Disconnect()
    {
        ++generation;
        var connection = active;
        active = null;
        if (connection != null)
        {
            connection.Stopped = true;
            var eventStream = connection.Stream;
            if (eventStream != null)
            {
                eventStream.Abort();
            }

            ThreadPool.QueueUserWorkItem(delegate {
                try
                {
                    connection.Call("logout", "");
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
            });
        }
        login.Enabled = user.Enabled = password.Enabled = server.Enabled = true;
        login.Text = "连接";
        AcceptButton = login;
        foreach (var tabButton in tabs)
        {
            tabButton.Enabled = false;
        }

        lab.Visible = gmBtn.Visible = backupBtn.Visible = false;
        info.Text = "已断开";
        refresh.Enabled = false;
        grid.Columns.Clear();
        live.Clear();
    }
}
}
