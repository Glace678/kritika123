// 【模块职责】后台事件流与 UI 投递。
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

    void Listen(Connection connection, int id)
    {
        int backoff = 1000;
        while (!connection.Stopped)
        {
            try
            {
                ConsumeEventStream(connection, id, ref backoff);
            }
            catch (Exception exception)
            {
                string error = Error(exception);
                if (error.StartsWith("凭据", StringComparison.Ordinal))
                {
                    Post(id, delegate {
                        Disconnect();
                        info.Text = error;
                    });
                    return;
                }
                Post(id, delegate
                {
                    info.Text = error + " 自动重连中。";
                });
            }
            if (!connection.Stopped)
            {
                Thread.Sleep(backoff);
                backoff = Math.Min(15000, backoff * 2);
            }
        }
    }
    void ConsumeEventStream(Connection connection, int id, ref int backoff)
    {
        var eventRequest = connection.Request("events");
        connection.Stream = eventRequest;
        using (var reply = eventRequest.GetResponse())
        {
            using (var lines = new StreamReader(reply.GetResponseStream(), Encoding.UTF8))
            {
                ProcessEventLines(connection, id, lines, ref backoff);
            }
        }
    }

    void ProcessEventLines(Connection connection, int id, StreamReader lines, ref int backoff)
    {
        string text;
        while (!connection.Stopped && (text = lines.ReadLine()) != null)
        {
            if (!text.StartsWith("data: ", StringComparison.Ordinal))
            {
                continue;
            }

            Json data = Decode(text.Substring(6));
            backoff = 1000;
            Post(id, delegate {
                live.Add(Convert.ToInt32(data["online"]), Convert.ToInt32(data["heapMiB"]));
                if (selected == 0)
                {
                    Render(new Json[] { data });
                }
            });
        }
    }
}
}
