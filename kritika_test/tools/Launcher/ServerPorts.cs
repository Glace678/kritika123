// 【模块职责】读取和应用服务端口。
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

    private static int[] ReadServerPorts(string baseDir)
    {
        int game = DefaultServerPorts[0];
        int gateway = DefaultServerPorts[1];
        int ws = DefaultServerPorts[2];
        string cfg = Path.Combine(baseDir, @"ser\config.properties");
        if (File.Exists(cfg))
        {
            try
            {
                foreach (string raw in File.ReadAllLines(cfg, Encoding.UTF8))
                {
                    ApplyServerPort(raw, ref game, ref gateway, ref ws);
                }
            }
            catch (IOException)
            {
                FallbackJournal.Observe(FallbackKind.Configuration);
            }
            catch (UnauthorizedAccessException)
            {
                FallbackJournal.Observe(FallbackKind.Configuration);
            }
        }
        return new int[] { game, gateway, ws };
    }

    private static void ApplyServerPort(string raw, ref int game, ref int gateway, ref int ws)
    {
        string line = raw.Trim();
        if (line.Length == 0 || line.StartsWith("#", StringComparison.Ordinal))
        {
            return;
        }

        int separator = line.IndexOf('=');
        if (separator <= 0)
        {
            return;
        }

        string key = line.Substring(0, separator).Trim();
        int port;
        if (!int.TryParse(line.Substring(separator + 1).Trim(), NumberStyles.None,
                          CultureInfo.InvariantCulture, out port) ||
            port < 1 || port > 65535)
        {
            return;
        }

        if (key == "port.game")
        {
            game = port;
        }

        else if (key == "port.gateway")
        {
            gateway = port;
        }

        else if (key == "port.worldstatus")
        {
            ws = port;
        }
    }
}
}
