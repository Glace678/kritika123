// 【模块职责】启动自检与配置只读核对。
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

    private static void RecordCrashHint(string root, int code)
    {
        try
        {
            string log = Path.Combine(root, "launcher-p4-last-crash.txt");
            // Do not move dumps (they may contain sensitive in-memory data).
            File.WriteAllText(log,
                              DateTime.UtcNow.ToString("o", CultureInfo.InvariantCulture) +
                                  " ExitCode=" + code +
                                  ("\r\n检查本机 Client.p4-session.log、客户端目录及 Windows " +
                                   "错误报告/LocalDumps；转储不要上传。\r\n"),
                              new UTF8Encoding(false));
        }
        catch (IOException)
        {
            LocalFallbackDiagnostics.crashHintIo();
        }
        catch (UnauthorizedAccessException)
        {
            LocalFallbackDiagnostics.crashHintPermission();
        }
    }

    private static int RunSelfTest(string baseDir, string outPath)
    {
        string gameExe = Path.Combine(baseDir, "JFZR.exe");
        string configXml = Path.Combine(baseDir, "systemconfig.xml");
        string optionXml = Path.Combine(baseDir, "option.xml");
        string splashPng = Path.Combine(baseDir, "KritikaSplash.png");
        string iconIco = Path.Combine(baseDir, "Kritika.ico");
        string serDir = Path.Combine(baseDir, "ser");
        string javaExe = Path.Combine(serDir, @"runtime\bin\java.exe");
        string serverJar = Path.Combine(serDir, @"server-source\build\server.jar");
        string controlJson = Path.Combine(serDir, @"server-source\run\control.json");

        int[] serverPorts = ReadServerPorts(baseDir);
        bool filesOk =
            File.Exists(gameExe) && File.Exists(configXml) && File.Exists(javaExe) && File.Exists(serverJar);
        bool portsReady = IsServerReady(serverPorts);
        bool pingOk = SendControlVerb(controlJson, "PING");
        string optionStatus = CheckOptionXmlReadOnly(optionXml);
        bool gameRunning;
        using (Process existing = FindRunningGame(gameExe))
        {
            gameRunning = existing != null;
        }

        string report =
            string.Format("{{\r\n" + "  \"self_test\": true,\r\n" + "  \"files_ok\": {0},\r\n" +
                              "  \"splash_exists\": {1},\r\n" + "  \"icon_exists\": {2},\r\n" +
                              "  \"configured_ports\": [{7}, {8}, {9}],\r\n" + "  \"ports_ready\": {3},\r\n" +
                              "  \"control_ping_ok\": {4},\r\n" + "  \"option_xml\": \"{5}\",\r\n" +
                              "  \"game_currently_running\": {6}\r\n" + "}}",
                          filesOk ? "true" : "false",
                          File.Exists(splashPng) ? "true" : "false",
                          File.Exists(iconIco) ? "true" : "false",
                          portsReady ? "true" : "false",
                          pingOk ? "true" : "false",
                          Regex.Replace(optionStatus, "[^a-zA-Z0-9_(), :.=+-]", ""),
                          gameRunning ? "true" : "false",
                          serverPorts[0], serverPorts[1], serverPorts[2]);

        if (!string.IsNullOrEmpty(outPath))
        {
            File.WriteAllText(outPath, report, Encoding.UTF8);
        }
        return filesOk ? 0 : 1;
    }

    private static string CheckOptionXmlReadOnly(string path)
    {
        if (!File.Exists(path))
        {
            return "missing";
        }

        try
        {
            using (FileStream fs = File.OpenRead(path))
            {
                if (fs.ReadByte() != 0xFF || fs.ReadByte() != 0xFE)
                {
                    return "non_utf16le_bom";
                }
            }

            XmlDocument doc = ProfileSettings.ReadXml(path, 32L * 1024 * 1024);
            XmlNode opt = doc.SelectSingleNode("/allm/Option");
            if (opt == null)
            {
                return "missing_option_node";
            }

            XmlElement res = opt.SelectSingleNode("Resolution") as XmlElement;
            XmlElement mode = opt.SelectSingleNode("ScreenMode") as XmlElement;
            if (res == null || mode == null)
            {
                return "missing_display_nodes";
            }

            return "valid:" + res.GetAttribute("value") + ":mode=" + mode.GetAttribute("value");
        }
        catch
        {
            return "invalid_xml";
        }
    }
}
}
