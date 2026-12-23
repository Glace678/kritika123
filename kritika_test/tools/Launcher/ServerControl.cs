// 【模块职责】服务端就绪与退出控制。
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

    private static bool IsPortListening(string host, int port)
    {
        try
        {
            using (TcpClient tcp = new TcpClient())
            {
                IAsyncResult ar = tcp.BeginConnect(host, port, null, null);
                using (WaitHandle wait = ar.AsyncWaitHandle)
                {
                    if (!wait.WaitOne(500, false))
                    {
                        FallbackJournal.Observe(FallbackKind.Connection);
                        return false;
                    }
                }

                tcp.EndConnect(ar);
                return tcp.Connected;
            }
        }
        catch (SocketException)
        {
            FallbackJournal.Observe(FallbackKind.Connection);
            return false;
        }
    }

    private static bool IsServerReady(string host, int[] ports)
    {
        for (int portIndex = 0; portIndex < ports.Length; portIndex++)
        {
            if (!IsPortListening(host, ports[portIndex]))
            {
                return false;
            }
        }
        return true;
    }

    private static bool IsServerReady(int[] ports)
    {
        return IsServerReady("127.0.0.1", ports);
    }

    private static bool SendControlVerb(string controlJsonPath, string verb, int? ownPid = null)
    {
        if (!File.Exists(controlJsonPath))
        {
            return false;
        }

        try
        {
            string json = File.ReadAllText(controlJsonPath, Encoding.UTF8);
            Match pm = Regex.Match(json, "\"port\"\\s*:\\s*(\\d+)");
            Match tm = Regex.Match(json, "\"token\"\\s*:\\s*\"([^\"]+)\"");
            Match idm = Regex.Match(json, "\"pid\"\\s*:\\s*(\\d+)");
            if (!pm.Success || !tm.Success || !idm.Success)
            {
                return false;
            }

            int port;
            int pidNumber;
            if (!int.TryParse(pm.Groups[1].Value, out port) || port < 1 || port > 65535 ||
                !int.TryParse(idm.Groups[1].Value, out pidNumber) ||
                (ownPid.HasValue && ownPid.Value != pidNumber))
            {
                return false;
            }

            string token = tm.Groups[1].Value;
            string pid = idm.Groups[1].Value;

            using (TcpClient tcp = new TcpClient())
            {
                IAsyncResult ar = tcp.BeginConnect("127.0.0.1", port, null, null);
                using (WaitHandle wait = ar.AsyncWaitHandle)
                {
                    if (!wait.WaitOne(1500, false))
                    {
                        FallbackJournal.Observe(FallbackKind.Connection);
                        return false;
                    }
                }

                tcp.EndConnect(ar);
                using (NetworkStream ns = tcp.GetStream())
                {
                    ns.ReadTimeout = 2000;
                    byte[] payload = Encoding.ASCII.GetBytes(verb + " " + token + "\n");
                    ns.Write(payload, 0, payload.Length);
                    using (StreamReader reader = new StreamReader(ns, Encoding.ASCII))
                    {
                        string line = reader.ReadLine();
                        return string.Equals(line, "OK " + pid, StringComparison.Ordinal);
                    }
                }
            }
        }
        catch (SocketException)
        {
            FallbackJournal.Observe(FallbackKind.Connection);
            return false;
        }
        catch (IOException)
        {
            FallbackJournal.Observe(FallbackKind.FileRead);
            return false;
        }
        catch (UnauthorizedAccessException)
        {
            FallbackJournal.Observe(FallbackKind.FileRead);
            return false;
        }
    }

    private static void TryGracefulStopServer(string controlJsonPath, Process serverProc)
    {
        if (serverProc == null)
        {
            return;
        }

        try
        {
            if (!serverProc.HasExited && SendControlVerb(controlJsonPath, "STOP", serverProc.Id))
            {
                serverProc.WaitForExit(15000);
            }
        }
        catch (InvalidOperationException)
        {
            FallbackJournal.Observe(FallbackKind.Closing);
        }
        // Never force-kill a database-owning server merely because it did not acknowledge STOP.
    }
}
}
