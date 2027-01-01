// 【职责】GM 原生窗口的连接状态、断开处理和本地错误提示。
// 【上下游】窗口按钮调用既有 Connection；完成后在原 UI 线程更新界面。
// 【不变量】只接受当前连接代次的回复，断开仍清理当前会话。
// 【修改指引】以正常登录、主动断开和超时提示复核，不启动真实管理端会话。
using System;
using System.Net;
using System.Threading;

namespace Kritika
{
internal sealed partial class GMApp
{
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
        if (web != null && web.Response == null && web.Status == WebExceptionStatus.Timeout)
        {
            return "请求超时，请检查服务响应或稍后重试。";
        }
        var response = web == null ? null : web.Response as HttpWebResponse;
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
