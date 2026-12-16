// 【模块职责】检验本地视图计数、并发增量与显示范围；不创建 GM 窗口或连接服务器。
// 【上游入口与下游输出】用 /main:Kritika.GmViewDiagnosticsTest 单独编译并返回回执。
// 【线程模型与不变量】工作线程仅写进程内计数，主线程读取；无日志、用户信息或异常对象。
// 【安全修改指南（供人类与轻量 AI 阅读）】保留字段和公开读取面校验，不能把计数自测当作 GUI 实测。
using System;
using System.Reflection;
using System.Threading;

namespace Kritika
{
internal static class GmViewDiagnosticsTest
{
    private const int Rounds = 2000;

    private static void Check(bool condition, string label)
    {
        if (!condition)
        {
            throw new InvalidOperationException(label);
        }
    }

    private static void VerifyShape()
    {
        var scope = BindingFlags.Static | BindingFlags.NonPublic | BindingFlags.Public | BindingFlags.DeclaredOnly;
        var fields = typeof(GmViewDiagnostics).GetFields(scope);
        Check(fields.Length == 3, "counter count");
        foreach (var field in fields)
        {
            Check(field.FieldType == typeof(long) && field.IsPrivate, "only private counters");
        }

        var methods = typeof(GmViewDiagnostics).GetMethods(scope);
        Check(methods.Length == 4, "operation count");
        foreach (var method in methods)
        {
            Check(method.GetParameters().Length == 0, "no input payloads");
        }
    }

    private static void Update()
    {
        for (int i = 0; i < Rounds; i++)
        {
            GmViewDiagnostics.FontFallback();
            GmViewDiagnostics.CallbackUnavailable();
            GmViewDiagnostics.DisconnectUnconfirmed();
        }
    }

    private static void Main()
    {
        VerifyShape();
        const string clean = "仅本次启动，未写入磁盘。\r\n字体回退：0\r\n界面投递失败：0\r\n未确认退出：0";
        Check(GmViewDiagnostics.Summary() == clean, "initial status");
        GmViewDiagnostics.FontFallback();
        GmViewDiagnostics.CallbackUnavailable();
        GmViewDiagnostics.CallbackUnavailable();
        var one = new Thread(Update);
        var two = new Thread(Update);
        one.Start();
        two.Start();
        string current = GmViewDiagnostics.Summary();
        Check(current.StartsWith("仅本次启动，", StringComparison.Ordinal), "status scope");
        Check(one.Join(5000) && two.Join(5000), "worker completion");
        const string expected = "仅本次启动，未写入磁盘。\r\n字体回退：4001\r\n界面投递失败：4002\r\n未确认退出：4000";
        Check(GmViewDiagnostics.Summary() == expected, "preserve concurrent updates");
        Check(GmViewDiagnostics.Summary() == expected, "read must not reset");
        Console.WriteLine("local counters 4001 4002 4000; no GUI or network");
    }
}
}
