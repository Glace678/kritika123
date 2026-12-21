// 【模块职责】创建启动会话、显示启动窗并启动预热。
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
    // This session owns only the processes and temporary files it creates.
    // Keep startup, monitoring and cleanup in order so a failed launch cannot stop a shared server.
    private sealed partial class LaunchSession
    {
        private readonly string baseDir, gameExe, configXml, optionXml, splashPng, iconIco, serverDirectory;
        private readonly string javaExe, serverJar, controlJson, logDir;
        private readonly LaunchOptions flags;
        private readonly LaunchTrace trace;
        private readonly ProfileSettings profile;
        private readonly int activeHz;
        private readonly bool onBattery;
        private readonly int? targetFps, physxHz;

        private bool startedServerByMe, isRemote;
        private int[] serverPorts;
        private string targetHost;
        private Process serverProc, gameProc;
        private StreamWriter consoleOut, consoleErr;
        private SplashForm splash;
        private FileCacheWarmer warmer;
        private ThermalMonitor thermal;
        private FramePacingGovernor governor;
        private NotifyIcon tray;
        private string sessionConfig, sessionWorldList;

        public LaunchSession(string baseDir, LaunchOptions flags, LaunchTrace trace, ProfileSettings profile,
            string gameExe, int activeHz, bool onBattery, int? targetFps, int? physxHz)
        {
            this.baseDir = baseDir;
            this.flags = flags;
            this.trace = trace;
            this.profile = profile;
            this.gameExe = gameExe;
            this.activeHz = activeHz;
            this.onBattery = onBattery;
            this.targetFps = targetFps;
            this.physxHz = physxHz;
            configXml = Path.Combine(baseDir, "systemconfig.xml");
            optionXml = Path.Combine(baseDir, "option.xml");
            splashPng = Path.Combine(baseDir, "KritikaSplash.png");
            iconIco = Path.Combine(baseDir, "Kritika.ico");
            serverDirectory = Path.Combine(baseDir, "ser");
            javaExe = Path.Combine(serverDirectory, @"runtime\bin\java.exe");
            serverJar = Path.Combine(serverDirectory, @"server-source\build\server.jar");
            controlJson = Path.Combine(serverDirectory, @"server-source\run\control.json");
            logDir = Path.Combine(serverDirectory, @"server-source\logs");
        }

        public int ValidateBeforeLaunch()
        {
            if (!File.Exists(gameExe))
            {
                ShowError("找不到游戏主程序 JFZR.exe：\r\n" + gameExe);
                return 1;
            }
            if (!File.Exists(configXml))
            {
                ShowError("找不到本地配置文件 systemconfig.xml：\r\n" + configXml);
                return 1;
            }

            // If JFZR.exe from this directory is already running, focus it instead of launching a duplicate.
            Process existingGame = FindRunningGame(gameExe);
            if (existingGame != null)
            {
                using (existingGame)
                {
                    FocusProcessWindow(existingGame);
                }

                trace.Mark("existing_client");
                return 0;
            }
            return -1;
        }

        public int Run()
        {
            thermal = new ThermalMonitor();
            try
            {
                if (!PrepareSplash())
                {
                    return 2;
                }
                StartWarmup();
                int serverStatus = EnsureServer();
                if (serverStatus != 0)
                {
                    return serverStatus;
                }
                PrepareGameConfiguration();
                if (!StartGame())
                {
                    return 5;
                }
                bool shown = WaitForGameWindow();
                FinishSplash();
                return WaitForGameExit(shown);
            }
            catch (Exception error)
            {
                CloseSplash(splash);
                ShowError("启动《疾风之刃》时发生异常：\r\n" + error.Message);
                return 9;
            }
            finally
            {
                Cleanup();
            }
        }

        private bool PrepareSplash()
        {
            // Show official splash immediately (<50ms) so double-clicking .lnk/.exe gives instant
            // visual feedback.
            splash = new SplashForm(splashPng, iconIco);
            targetHost = flags.RemoteServer;
            isRemote = !string.IsNullOrEmpty(targetHost);
            if (!isRemote && !NativeMethods.SupportsLocalBundledJava())
            {
                string entered = PromptRemoteServerHost("", true);
                if (string.IsNullOrEmpty(entered) || LaunchOptions.IsLocalHost(entered) ||
                    !LaunchOptions.IsValidHost(entered))
                {
                    return false;
                }
                try
                {
                    LaunchOptions.SaveServerHost(baseDir, entered);
                }
                catch
                {
                    FallbackJournal.Observe(FallbackKind.Configuration);
                }
                targetHost = entered;
                isRemote = true;
            }
            trace.Status(splash,
                         isRemote ? ("正在连接远程服务端 " + targetHost) : "正在检测本地服务端状态");
            splash.Show();
            Application.DoEvents();
            trace.Mark("server_probe");
            if (LaunchOptions.IsP9Profile(flags.Profile))
            {
                thermal.Start();
            }

            return true;
        }

        private void StartWarmup()
        {
            try
            {
                warmer = new FileCacheWarmer(baseDir, flags.UseFastOverlay, profile.WarmupMiB, thermal);
            }
            catch (IOException)
            {
                trace.Mark("warmup_unavailable");
            }
            catch (UnauthorizedAccessException)
            {
                trace.Mark("warmup_unavailable");
            }

        }
    }
}
}
