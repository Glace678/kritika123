// 【模块职责】托盘、窗口可见性和用户选择。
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

    private static bool VisibleClientWindow(Process process)
    {
        try
        {
            process.Refresh();
            IntPtr handle = process.MainWindowHandle;
            return handle != IntPtr.Zero && NativeMethods.IsWindowVisible(handle);
        }
        catch (InvalidOperationException)
        {
            return false;
        }
        catch (System.ComponentModel.Win32Exception)
        {
            return false;
        }
    }

    private static int DesktopRefreshRate()
    {
        try
        {
            NativeMethods.DEVMODE mode = new NativeMethods.DEVMODE();
            mode.dmSize = (short)Marshal.SizeOf(typeof(NativeMethods.DEVMODE));
            return NativeMethods.EnumDisplaySettings(null, -1, ref mode) && mode.dmDisplayFrequency > 1
                       ? mode.dmDisplayFrequency
                       : 0;
        }
        catch (TypeLoadException)
        {
            FallbackJournal.Observe(FallbackKind.Display);
            return 0;
        }
        catch (ExternalException)
        {
            FallbackJournal.Observe(FallbackKind.Display);
            return 0;
        }
    }

    private static NotifyIcon CreateTray(string root, Process game)
    {
        NotifyIcon tray = new NotifyIcon();
        tray.Text = "疾风之刃本地启动器：下次启动档位";
        tray.Icon = SystemIcons.Application;
        tray.ContextMenuStrip = new ContextMenuStrip();
        tray.ContextMenuStrip.Items.Add("画面、帧率与声音设置…", null, delegate
        {
            OpenPlayerSettings(root);
        });
        InGameSettingsAccess.Attach(tray, game, root);
        tray.ContextMenuStrip.Items.Add("下次启动：保留原设置", null,
                                        delegate
                                        {
                                            SaveTrayChoice(root, LaunchOptions.Existing, tray);
                                        });
        foreach (string name in LaunchOptions.Names)
        {
            if (LaunchOptions.IsP6Profile(name))
            {
                continue;
            }

            AddTrayChoice(tray.ContextMenuStrip.Items, root, tray, name, "下次启动：" + name);
        }
        AddTrayChoice(tray.ContextMenuStrip.Items, root, tray, "auto", "下次启动：自动识别显卡和供电");
        ToolStripMenuItem p6Menu = new ToolStripMenuItem("P6 档位（下次启动生效）");
        tray.ContextMenuStrip.Items.Add(p6Menu);
        foreach (string name in LaunchOptions.P6Profiles())
        {
            AddTrayChoice(p6Menu.DropDownItems, root, tray, name, name);
        }

        tray.ContextMenuStrip.Items.Add("联机/远程服务器地址（XP/32位或局域网）...", null, delegate {
            try
            {
                string srvFile = Path.Combine(root, "launcher-server.txt");
                string cur = File.Exists(srvFile) ? File.ReadAllText(srvFile).Trim() : "";
                string next = PromptRemoteServerHost(cur, false);
                if (next == null)
                {
                    return;
                }

                LaunchOptions.SaveServerHost(root, next);
                tray.ShowBalloonTip(2500, "服务器地址已保存（下次启动生效）",
                                    LaunchOptions.IsLocalHost(next) ? "本机离线单机模式 (127.0.0.1)" : next,
                                    ToolTipIcon.Info);
            }
            catch (Exception error)
            {
                tray.ShowBalloonTip(2500, "保存服务器地址失败", error.Message, ToolTipIcon.Warning);
            }
        });
        tray.ContextMenuStrip.Items.Add("诊断：本机回退计数（不含路径）", null, delegate {
            MessageBox.Show(LocalFallbackDiagnostics.Summary(), "本机回退计数",
                            MessageBoxButtons.OK, MessageBoxIcon.Information);
        });
        tray.ContextMenuStrip.Items.Add("诊断：本机日志与转储位置", null, delegate {
            try
            {
                Process.Start("explorer.exe", "\"" + root + "\"");
            }
            catch
            {
                LocalFallbackDiagnostics.openLogFolder();
            }
        });
        tray.Visible = true;
        return tray;
    }

    private static void AddTrayChoice(ToolStripItemCollection items, string root, NotifyIcon tray,
                                      string profile, string label)
    {
        items.Add(label, null, delegate
        {
            SaveTrayChoice(root, profile, tray);
        });
    }

    private static void SaveTrayChoice(string root, string choice, NotifyIcon tray)
    {
        try
        {
            LaunchOptions.SaveChoice(root, choice);
            tray.ShowBalloonTip(2000, "下次启动生效", choice, ToolTipIcon.Info);
        }
        catch (IOException)
        {
            tray.ShowBalloonTip(2000, "未能保存档位", "请检查本地文件。", ToolTipIcon.Warning);
        }
        catch (UnauthorizedAccessException)
        {
            tray.ShowBalloonTip(2000, "未能保存档位", "请检查目录权限。", ToolTipIcon.Warning);
        }
    }
}
}
