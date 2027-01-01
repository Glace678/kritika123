// 【模块职责】用本机回环 HttpListener 验证 GMApiClient 短超时、在途取消、退避重试与熔断器。
// 【上游入口与下游输出】用 /main:Kritika.L151_ResilienceCircuitBreakerTest 独立编译并输出校验结果。
// 【线程模型与不变量】仅监听 127.0.0.1 临时端口，不访问远端主机、真实账户或真实存档。
// 【安全修改指南（供人类与轻量 AI 阅读）】保持每个用例独立复位服务状态，不引入生产凭据或固定端口。
using System;
using System.Collections;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using Json = System.Collections.Generic.Dictionary<string, object>;

namespace Kritika
{
internal static class L151_ResilienceCircuitBreakerTest
{
    private sealed class LoopbackStub : IDisposable
    {
        private readonly HttpListener listener;
        private readonly Thread worker;
        private volatile bool stopping;
        public readonly Uri Root;
        public volatile Func<HttpListenerContext, int, bool> Handler;
        private int hits;

        public LoopbackStub()
        {
            int port = PickFreePort();
            Root = new Uri("http://127.0.0.1:" + port + "/");
            listener = new HttpListener();
            listener.Prefixes.Add(Root.ToString());
            listener.Start();
            worker = new Thread(ServeLoop);
            worker.IsBackground = true;
            worker.Start();
        }

        public int Hits
        {
            get { return Interlocked.CompareExchange(ref hits, 0, 0); }
        }

        public void Reset(Func<HttpListenerContext, int, bool> handler)
        {
            Handler = handler;
            Interlocked.Exchange(ref hits, 0);
        }

        private void ServeLoop()
        {
            while (!stopping)
            {
                HttpListenerContext ctx;
                try
                {
                    ctx = listener.GetContext();
                }
                catch (HttpListenerException)
                {
                    return;
                }
                catch (ObjectDisposedException)
                {
                    return;
                }
                int seq = Interlocked.Increment(ref hits);
                var t = new Thread((ThreadStart)delegate { Dispatch(ctx, seq); });
                t.IsBackground = true;
                t.Start();
            }
        }

        private void Dispatch(HttpListenerContext ctx, int seq)
        {
            try
            {
                var fn = Handler;
                if (fn == null || !fn(ctx, seq))
                {
                    WriteJson(ctx, 200, "{\"rows\":[{\"ok\":true}]}");
                }
            }
            catch (HttpListenerException)
            {
                SafeAbort(ctx);
            }
            catch (IOException)
            {
                SafeAbort(ctx);
            }
            catch (ObjectDisposedException)
            {
                SafeAbort(ctx);
            }
        }

        public void Dispose()
        {
            stopping = true;
            try
            {
                listener.Stop();
                listener.Close();
            }
            catch (ObjectDisposedException)
            {
                stopping = true;
            }
        }
    }

    private static void SafeAbort(HttpListenerContext ctx)
    {
        try
        {
            ctx.Response.Abort();
        }
        catch (ObjectDisposedException)
        {
            GC.KeepAlive(ctx);
        }
    }

    private static int PickFreePort()
    {
        var probe = new TcpListener(IPAddress.Loopback, 0);
        probe.Start();
        int port = ((IPEndPoint)probe.LocalEndpoint).Port;
        probe.Stop();
        return port;
    }

    private static void WriteJson(HttpListenerContext ctx, int statusCode, string json)
    {
        byte[] bytes = Encoding.UTF8.GetBytes(json);
        ctx.Response.StatusCode = statusCode;
        ctx.Response.ContentType = "application/json; charset=utf-8";
        ctx.Response.ContentLength64 = bytes.Length;
        ctx.Response.OutputStream.Write(bytes, 0, bytes.Length);
        ctx.Response.OutputStream.Close();
    }

    private static void Check(bool condition, string label)
    {
        if (!condition)
        {
            throw new InvalidOperationException("ASSERTION FAILED: " + label);
        }
    }

    private static void TestSingleSlowViewTimeout(LoopbackStub stub)
    {
        stub.Reset(delegate(HttpListenerContext ctx, int seq) {
            Thread.Sleep(4500);
            WriteJson(ctx, 200, "{\"rows\":[{\"late\":true}]}");
            return true;
        });
        var client = new GMApp.Connection(stub.Root);
        var sw = Stopwatch.StartNew();
        bool failed = false;
        try
        {
            client.Call("view?view=fairplay", null);
        }
        catch (WebException)
        {
            failed = true;
        }
        sw.Stop();
        Check(failed, "slow fairplay view must fail on timeout");
        Check(sw.ElapsedMilliseconds <= 3000, "slow view timeout exceeded 3000ms: " + sw.ElapsedMilliseconds);
        Console.WriteLine("PASS TestSingleSlowViewTimeout (" + sw.ElapsedMilliseconds + "ms)");
    }

    private static void TestConcurrentRefreshAbortsStale(LoopbackStub stub)
    {
        stub.Reset(delegate(HttpListenerContext ctx, int seq) {
            if (ctx.Request.RawUrl.Contains("latest=1"))
            {
                WriteJson(ctx, 200, "{\"rows\":[{\"fresh\":true}]}");
                return true;
            }
            Thread.Sleep(4500);
            WriteJson(ctx, 200, "{\"rows\":[{\"stale\":true}]}");
            return true;
        });
        var client = new GMApp.Connection(stub.Root);
        int cancelledCount = 0;
        var workers = new Thread[7];
        for (int i = 0; i < workers.Length; i++)
        {
            int idx = i;
            workers[i] = new Thread((ThreadStart)delegate {
                try
                {
                    client.Call("view?view=fairplay&seq=" + idx, null);
                }
                catch (WebException)
                {
                    Interlocked.Increment(ref cancelledCount);
                }
            });
            workers[i].Start();
            Thread.Sleep(40);
        }
        var sw = Stopwatch.StartNew();
        Json fresh = client.Call("view?view=fairplay&latest=1", null);
        sw.Stop();
        for (int i = 0; i < workers.Length; i++)
        {
            Check(workers[i].Join(4000), "stale view worker did not exit promptly");
        }
        Check(sw.ElapsedMilliseconds <= 1500, "latest view blocked by stale pool: " + sw.ElapsedMilliseconds);
        Check(fresh["rows"] is IEnumerable, "latest view response missing rows");
        Check(cancelledCount >= 6, "expected superseded views to cancel, got " + cancelledCount);
        Json after = client.Call("view?view=fairplay&latest=1", null);
        Check(after["rows"] is IEnumerable, "cancelled views must not trip circuit breaker");
        Console.WriteLine("PASS TestConcurrentRefreshAbortsStale (" + sw.ElapsedMilliseconds + "ms, cancelled=" + cancelledCount + ")");
    }

    private static void TestTransient503ReadRetry(LoopbackStub stub)
    {
        stub.Reset(delegate(HttpListenerContext ctx, int seq) {
            if (seq == 1)
            {
                WriteJson(ctx, 503, "{\"error\":\"busy\"}");
                return true;
            }
            WriteJson(ctx, 200, "{\"rows\":[{\"recovered\":true}]}");
            return true;
        });
        var client = new GMApp.Connection(stub.Root);
        var sw = Stopwatch.StartNew();
        Json result = client.Call("view?view=fairplay", null);
        sw.Stop();
        Check(stub.Hits == 2, "expected exactly 1 retry (2 hits), got " + stub.Hits);
        Check(sw.ElapsedMilliseconds <= 2800, "retry exceeded 2800ms budget: " + sw.ElapsedMilliseconds);
        Check(result["rows"] is IEnumerable, "recovered response missing rows");
        Console.WriteLine("PASS TestTransient503ReadRetry (" + sw.ElapsedMilliseconds + "ms, hits=" + stub.Hits + ")");
    }

    private static void TestCircuitBreakerOpenAndHalfOpenRecovery(LoopbackStub stub)
    {
        Check(GMApp.Connection.CircuitFailureThreshold == 3, "threshold must be 3");
        Check(GMApp.Connection.CircuitOpenDurationMs == 5000, "default open window must be 5000ms");
        int allowOk = 0;
        stub.Reset(delegate(HttpListenerContext ctx, int seq) {
            if (Interlocked.CompareExchange(ref allowOk, 0, 0) == 1)
            {
                WriteJson(ctx, 200, "{\"rows\":[{\"probe\":\"ok\"}]}");
                return true;
            }
            Thread.Sleep(4500);
            WriteJson(ctx, 200, "{\"rows\":[{\"late\":true}]}");
            return true;
        });
        var client = new GMApp.Connection(stub.Root, 600);
        for (int i = 0; i < 3; i++)
        {
            bool timedOut = false;
            try
            {
                client.Call("view?view=fairplay", null);
            }
            catch (WebException)
            {
                timedOut = true;
            }
            Check(timedOut, "expected timeout on attempt " + (i + 1));
        }
        int hitsBeforeShortCircuit = stub.Hits;
        var sw = Stopwatch.StartNew();
        bool circuitOpened = false;
        try
        {
            client.Call("view?view=fairplay", null);
        }
        catch (CircuitOpenException)
        {
            circuitOpened = true;
        }
        sw.Stop();
        Check(circuitOpened, "4th call must throw CircuitOpenException");
        Check(sw.ElapsedMilliseconds < 200, "circuit short-circuit too slow: " + sw.ElapsedMilliseconds);
        Check(stub.Hits == hitsBeforeShortCircuit, "open circuit must not hit server");

        Interlocked.Exchange(ref allowOk, 1);
        Thread.Sleep(700);
        Json probe = client.Call("view?view=fairplay", null);
        Check(probe["rows"] is IEnumerable, "half-open probe must succeed");
        Json afterReset = client.Call("view?view=fairplay", null);
        Check(afterReset["rows"] is IEnumerable, "closed circuit must allow subsequent calls");
        Console.WriteLine("PASS TestCircuitBreakerOpenAndHalfOpenRecovery (shortCircuit=" + sw.ElapsedMilliseconds + "ms)");
    }

    private static void TestClient4xxExcludedFromCircuitBreaker(LoopbackStub stub)
    {
        int[] codes = { 400, 403, 403, 404 };
        stub.Reset(delegate(HttpListenerContext ctx, int seq) {
            if (seq <= codes.Length)
            {
                WriteJson(ctx, codes[seq - 1], "{\"error\":\"client\"}");
                return true;
            }
            WriteJson(ctx, 200, "{\"rows\":[{\"ok\":true}]}");
            return true;
        });
        var client = new GMApp.Connection(stub.Root);
        for (int i = 0; i < codes.Length; i++)
        {
            bool gotWebError = false;
            try
            {
                client.Call("view?view=fairplay", null);
            }
            catch (CircuitOpenException)
            {
                throw new InvalidOperationException("4xx must never open circuit breaker");
            }
            catch (WebException)
            {
                gotWebError = true;
            }
            Check(gotWebError, "expected WebException for 4xx");
        }
        Check(stub.Hits == codes.Length, "4xx must not auto-retry, hits=" + stub.Hits);
        Json ok = client.Call("view?view=fairplay", null);
        Check(ok["rows"] is IEnumerable, "call after 4xx must succeed without circuit open");
        Console.WriteLine("PASS TestClient4xxExcludedFromCircuitBreaker");
    }

    private static void TestUnauthorized401StopsClientWithoutCircuitOpen(LoopbackStub stub)
    {
        stub.Reset(delegate(HttpListenerContext ctx, int seq) {
            WriteJson(ctx, 401, "{\"error\":\"unauthorized\"}");
            return true;
        });
        var client = new GMApp.Connection(stub.Root);
        bool gotWebError = false;
        try
        {
            client.Call("view?view=fairplay", null);
        }
        catch (CircuitOpenException)
        {
            throw new InvalidOperationException("401 must never open circuit breaker");
        }
        catch (WebException)
        {
            gotWebError = true;
        }
        Check(gotWebError, "expected WebException for 401");
        Check(stub.Hits == 1, "401 must not auto-retry, hits=" + stub.Hits);
        Check(client.Stopped, "401 must stop client connection via unified cleanup");
        Console.WriteLine("PASS TestUnauthorized401StopsClientWithoutCircuitOpen");
    }

    private static void TestPostWritesNeverRetry(LoopbackStub stub)
    {
        string[] writePaths = { "gm", "lab", "login" };
        for (int i = 0; i < writePaths.Length; i++)
        {
            stub.Reset(delegate(HttpListenerContext ctx, int seq) {
                WriteJson(ctx, 503, "{\"error\":\"unavailable\"}");
                return true;
            });
            var client = new GMApp.Connection(stub.Root);
            bool failed = false;
            try
            {
                client.Call(writePaths[i], "action=test");
            }
            catch (WebException)
            {
                failed = true;
            }
            Check(failed, "POST " + writePaths[i] + " should fail on 503");
            Check(stub.Hits == 1, "POST " + writePaths[i] + " must never auto-retry, hits=" + stub.Hits);
        }
        Console.WriteLine("PASS TestPostWritesNeverRetry");
    }

    private static void TestEventStreamIndependentConfig(LoopbackStub stub)
    {
        stub.Reset(delegate(HttpListenerContext ctx, int seq) {
            if (ctx.Request.RawUrl.EndsWith("/api/events", StringComparison.Ordinal))
            {
                ctx.Response.StatusCode = 200;
                ctx.Response.ContentType = "text/event-stream";
                byte[] line = Encoding.UTF8.GetBytes("data: {\"online\":1,\"heapMiB\":64}\n\n");
                ctx.Response.OutputStream.Write(line, 0, line.Length);
                ctx.Response.OutputStream.Flush();
                Thread.Sleep(250);
                ctx.Response.OutputStream.Write(line, 0, line.Length);
                ctx.Response.OutputStream.Close();
                return true;
            }
            WriteJson(ctx, 200, "{\"rows\":[{\"ok\":true}]}");
            return true;
        });
        var client = new GMApp.Connection(stub.Root);
        var viewReq = client.Request("view?view=fairplay");
        var eventReq = client.Request("events");
        Check(viewReq.Timeout == GMApp.Connection.ViewTimeoutMs && viewReq.ReadWriteTimeout == 2500,
              "view request timeout must be 2500ms");
        Check(eventReq.Timeout == GMApp.Connection.EventStreamTimeoutMs && eventReq.ReadWriteTimeout == 8000,
              "events stream timeout must remain 8000ms");
        client.Stream = eventReq;
        using (var reply = eventReq.GetResponse())
        using (var reader = new StreamReader(reply.GetResponseStream(), Encoding.UTF8))
        {
            string first = reader.ReadLine();
            Json viewRes = client.Call("view?view=fairplay", null);
            Check(viewRes["rows"] is IEnumerable, "concurrent view call failed");
            string second = reader.ReadLine();
            string third = reader.ReadLine();
            Check(first != null && first.StartsWith("data: ", StringComparison.Ordinal), "first SSE event missing");
            Check((second != null && second.StartsWith("data: ", StringComparison.Ordinal)) ||
                  (third != null && third.StartsWith("data: ", StringComparison.Ordinal)),
                  "SSE stream was interrupted by view call");
        }
        client.Stream = null;
        Console.WriteLine("PASS TestEventStreamIndependentConfig");
    }

    private static void Main()
    {
        using (var stub = new LoopbackStub())
        {
            TestSingleSlowViewTimeout(stub);
            TestConcurrentRefreshAbortsStale(stub);
            TestTransient503ReadRetry(stub);
            TestCircuitBreakerOpenAndHalfOpenRecovery(stub);
            TestClient4xxExcludedFromCircuitBreaker(stub);
            TestUnauthorized401StopsClientWithoutCircuitOpen(stub);
            TestPostWritesNeverRetry(stub);
            TestEventStreamIndependentConfig(stub);
        }
        Console.WriteLine("ALL L151 RESILIENCE & CIRCUIT BREAKER TESTS PASSED");
    }
}
}
