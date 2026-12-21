// 【模块职责】仅管理本会话拥有的服务端进程。
// 【上游入口与下游输出】按 Program 和 LaunchOptions 读取本机配置，通过档位设定及 Windows 接口启动客户端。
// 【线程模型与不变量】区分启动窗口与后台温控/预热线程；保持默认档位和进程退出清理。
// 【安全修改指南（供人类与轻量 AI 阅读）】修改档位、路径或温控前复测启动参数，并在 Windows 隔离目录验证。
using System;
using System.Diagnostics;
using System.Collections.Generic;
using System.Globalization;
using System.Security.Cryptography;
using System.Drawing;
using System.IO;
using System.Net.Sockets;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;
using System.Xml;

namespace KritikaOfflineLauncher
{
internal static partial class Program
{
    private sealed partial class LaunchSession
    {

        private int EnsureServer()
        {
            serverPorts = ReadServerPorts(baseDir);
            if (isRemote)
            {
                return CheckRemoteServer();
            }
            if (IsServerReady("127.0.0.1", serverPorts))
            {
                return 0;
            }
            return StartLocalServer();
        }

        private int CheckRemoteServer()
        {
            if (!IsPortListening(targetHost, serverPorts[1]) &&
                !IsPortListening(targetHost, serverPorts[2]))
            {
                CloseSplash(splash);
                ShowError("无法连接远程服务端 " + targetHost + "（端口 " + serverPorts[1] + "/" +
                          serverPorts[2] + "）。\r\n" +
                          "请确认服务端已启动并放行防火墙，或在托盘菜单中重新设置服务器地址。");
                return 4;
            }
            return 0;
        }

        private int StartLocalServer()
        {
            if (!File.Exists(javaExe) || !File.Exists(serverJar))
            {
                CloseSplash(splash);
                ShowError("找不到本地服务端运行时或服务端程序：\r\n" + javaExe + "\r\n" + serverJar);
                return 2;
            }

            trace.Mark("server_start");
            trace.Status(splash, "正在启动《疾风之刃》本地服务端");
            Application.DoEvents();

            Directory.CreateDirectory(logDir);
            consoleOut =
                new StreamWriter(Path.Combine(logDir, "console.log"), false, new UTF8Encoding(false));
            consoleOut.AutoFlush = true;
            consoleErr = new StreamWriter(Path.Combine(logDir, "console-error.log"), false,
                                          new UTF8Encoding(false));
            consoleErr.AutoFlush = true;

            serverProc = new Process();
            serverProc.StartInfo = CreateServerStartInfo();
            WireServerConsole();
            if (!serverProc.Start())
            {
                throw new IOException("无法启动本地服务端。");
            }

            startedServerByMe = true;
            serverProc.BeginOutputReadLine();
            serverProc.BeginErrorReadLine();

            return WaitForLocalServer();
        }

        private ProcessStartInfo CreateServerStartInfo()
        {
            ProcessStartInfo psi = new ProcessStartInfo();
            psi.FileName = javaExe;
            bool ecoServer = P9Adapter.Eco(flags.Profile);
            bool hasWaterNav = File.Exists(Path.Combine(serverDirectory, @"data\water_zones_nav.json"));
            string navFlags =
                (hasWaterNav && flags.Profile != "potato-512mb-720p-30fps")
                    ? "-Djfzr.p9.physics=true -Djfzr.p9.waterNav=data/water_zones_nav.json "
                    : "";
            string heap = ResolveServerHeap(ecoServer);
            psi.Arguments = heap + navFlags +
                            "-Dfile.encoding=UTF-8 --enable-native-access=ALL-UNNAMED " +
                            "-Djfzr.config=config.properties -Djfzr.log.dir=server-source/logs " +
                            "-Djfzr.control.file=server-source/run/control.json " +
                            "-cp \"server-source/build/server.jar;app/lib/*\" org.jfzr.Bootstrap";
            psi.WorkingDirectory = serverDirectory;
            psi.UseShellExecute = false;
            psi.CreateNoWindow = true;
            psi.RedirectStandardOutput = true;
            psi.RedirectStandardError = true;
            psi.StandardOutputEncoding = Encoding.UTF8;
            psi.StandardErrorEncoding = Encoding.UTF8;

            return psi;
        }

        private static string ResolveServerHeap(bool ecoServer)
        {
            // ZGC on Windows requires Windows 10 1803 (Build 17134+); Win7 SP1 / Win8 / Win8.1 /
            // early Win10 use low-pause G1GC.
            string heap;
            if (ecoServer)
            {
                heap = "-Xms24m -Xmx160m -XX:+UseSerialGC -XX:TieredStopAtLevel=1 " +
                       "-XX:ActiveProcessorCount=2 " +
                       "-XX:MinHeapFreeRatio=5 -XX:MaxHeapFreeRatio=20 -XX:-ShrinkHeapInSteps " +
                       "-XX:PerfDataSamplingInterval=5000 -XX:ReservedCodeCacheSize=48m " +
                       "-Djfzr.p9.eco=true -Djfzr.p9.aoi=true " +
                       "-Dio.netty.allocator.numHeapArenas=1 -Dio.netty.allocator.numDirectArenas=1 ";
            }
            else if (NativeMethods.SupportsZgcOnWindows())
            {
                heap = "-XX:+UseZGC -Xms48m -Xmx512m -XX:ZUncommitDelay=30 " +
                       "-XX:ActiveProcessorCount=4 " + "-Dio.netty.allocator.numHeapArenas=2 " +
                       "-Dio.netty.allocator.numDirectArenas=2 -Djfzr.p9.aoi=true ";
            }
            else
            {
                heap = "-XX:+UseG1GC -XX:MaxGCPauseMillis=10 -Xms48m -Xmx384m " +
                       "-XX:ActiveProcessorCount=4 " +
                       "-XX:MinHeapFreeRatio=10 -XX:MaxHeapFreeRatio=30 " +
                       "-Dio.netty.allocator.numHeapArenas=2 " +
                       "-Dio.netty.allocator.numDirectArenas=2 -Djfzr.p9.aoi=true ";
            }
            return heap;
        }

        private void WireServerConsole()
        {
            object outLock = new object();
            object errLock = new object();
            serverProc.OutputDataReceived += delegate(object sender, DataReceivedEventArgs eventArgs)
            {
                WriteServerOutput(consoleOut, outLock, eventArgs.Data);
            };
            serverProc.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs eventArgs)
            {
                WriteServerOutput(consoleErr, errLock, eventArgs.Data);
            };
        }

        private static void WriteServerOutput(StreamWriter writer, object gate, string line)
        {
            if (line == null)
            {
                return;
            }
            lock (gate)
            {
                try
                {
                    writer.WriteLine(line);
                }
                catch
                {
                    FallbackJournal.Observe(FallbackKind.Output);
                }
            }
        }

        private int WaitForLocalServer()
        {
            DateTime deadline = DateTime.UtcNow.AddSeconds(90);
            bool ready = false;
            int lastTick = -1;
            while (DateTime.UtcNow < deadline)
            {
                Application.DoEvents();
                if (serverProc.HasExited)
                {
                    CloseSplash(splash);
                    ShowError("本地服务端启动意外退出（退出码 " + serverProc.ExitCode +
                              "）。\r\n请查看日志：" + Path.Combine(logDir, "console-error.log"));
                    return 3;
                }
                if (IsServerReady("127.0.0.1", serverPorts))
                {
                    ready = true;
                    break;
                }
                int seconds = (int)(trace.Milliseconds / 1000);
                if (seconds != lastTick)
                {
                    lastTick = seconds;
                    trace.Status(splash, "等待本机服务端端口");
                }
                Thread.Sleep(200);
            }

            if (!ready)
            {
                CloseSplash(splash);
                ShowError("本地服务端在 90 秒内未完成端口 " +
                          string.Format("{0}/{1}/{2}", serverPorts[0], serverPorts[1], serverPorts[2]) +
                          " 就绪。\r\n请查看日志：" + Path.Combine(logDir, "server.log"));
                return 4;
            }
            return 0;
        }
    }
}
}
