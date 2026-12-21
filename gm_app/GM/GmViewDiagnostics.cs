// 【模块职责】本次 GM 窗口显示回退计数。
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
// 只统计当前进程内的三类界面回退。没有异常参数，不能读取配置、路径、用户输入或响应。
internal static class GmViewDiagnostics
{
    private static long fontFallbacks;
    private static long droppedCallbacks;
    private static long unconfirmedDisconnects;

    internal static void FontFallback()
    {
        Interlocked.Increment(ref fontFallbacks);
    }

    internal static void CallbackUnavailable()
    {
        Interlocked.Increment(ref droppedCallbacks);
    }

    internal static void DisconnectUnconfirmed()
    {
        Interlocked.Increment(ref unconfirmedDisconnects);
    }

    // 后台线程和 UI 线程并发计数；不持有 Form，不在回调失败时反过来调用 BeginInvoke。
    internal static string Summary()
    {
        return string.Format(System.Globalization.CultureInfo.InvariantCulture,
            "仅本次启动，未写入磁盘。\r\n字体回退：{0}\r\n界面投递失败：{1}\r\n未确认退出：{2}",
            Interlocked.Read(ref fontFallbacks), Interlocked.Read(ref droppedCallbacks),
            Interlocked.Read(ref unconfirmedDisconnects));
    }
}
}
