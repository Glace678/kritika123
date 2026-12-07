using System;
using System.Diagnostics;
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

[assembly: AssemblyTitle("疾风之刃 单机版")]
[assembly: AssemblyDescription("《疾风之刃》本地单机版一键启动程序")]
[assembly: AssemblyProduct("疾风之刃")]
[assembly: AssemblyVersion("3.0.0.0")]
[assembly: AssemblyFileVersion("3.0.0.0")]

namespace KritikaOfflineLauncher
{
    internal static class NativeMethods
    {
        public const int SW_RESTORE = 9;

        [DllImport("user32.dll")]
        public static extern bool SetProcessDPIAware();

        [DllImport("user32.dll")]
        public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

        [DllImport("user32.dll")]
        public static extern bool SetForegroundWindow(IntPtr hWnd);

        [DllImport("user32.dll")]
        public static extern bool IsIconic(IntPtr hWnd);

        [DllImport("user32.dll")]
        public static extern bool IsWindowVisible(IntPtr hWnd);

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        public struct DEVMODE
        {
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)]
            public string dmDeviceName;
            public short dmSpecVersion;
            public short dmDriverVersion;
            public short dmSize;
            public short dmDriverExtra;
            public int dmFields;
            public int dmPositionX;
            public int dmPositionY;
            public int dmDisplayOrientation;
            public int dmDisplayFixedOutput;
            public short dmColor;
            public short dmDuplex;
            public short dmYResolution;
            public short dmTTOption;
            public short dmCollate;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)]
            public string dmFormName;
            public short dmLogPixels;
            public int dmBitsPerPel;
            public int dmPelsWidth;
            public int dmPelsHeight;
            public int dmDisplayFlags;
            public int dmDisplayFrequency;
            public int dmICMMethod;
            public int dmICMIntent;
            public int dmMediaType;
            public int dmDitherType;
            public int dmReserved1;
            public int dmReserved2;
            public int dmPanningWidth;
            public int dmPanningHeight;
        }

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        public static extern bool EnumDisplaySettings(string lpszDeviceName, int iModeNum, ref DEVMODE lpDevMode);
    }

    internal sealed class SplashForm : Form
    {
        private readonly Label statusLabel;

        public SplashForm(string splashImagePath, string iconPath)
        {
            this.FormBorderStyle = FormBorderStyle.None;
            this.StartPosition = FormStartPosition.CenterScreen;
            this.ShowInTaskbar = true;
            this.TopMost = true;
            this.Text = "疾风之刃";
            this.ClientSize = new Size(560, 356);
            this.BackColor = Color.FromArgb(18, 20, 26);

            if (File.Exists(iconPath))
            {
                try { this.Icon = new Icon(iconPath); } catch { }
            }

            PictureBox pic = new PictureBox();
            pic.Dock = DockStyle.Top;
            pic.Height = 304;
            pic.SizeMode = PictureBoxSizeMode.Zoom;
            pic.BackColor = Color.FromArgb(14, 16, 22);
            if (File.Exists(splashImagePath))
            {
                try
                {
                    using (FileStream fs = new FileStream(splashImagePath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
                    {
                        pic.Image = Image.FromStream(fs);
                    }
                }
                catch { }
            }

            Panel footer = new Panel();
            footer.Dock = DockStyle.Fill;
            footer.BackColor = Color.FromArgb(24, 27, 36);
            footer.Padding = new Padding(14, 0, 14, 0);

            statusLabel = new Label();
            statusLabel.Dock = DockStyle.Fill;
            statusLabel.ForeColor = Color.FromArgb(235, 240, 248);
            statusLabel.Font = new Font("Microsoft YaHei UI", 9.5f, FontStyle.Regular);
            statusLabel.TextAlign = ContentAlignment.MiddleLeft;
            statusLabel.Text = "正在启动《疾风之刃》本地服务端，请稍候...";

            ProgressBar bar = new ProgressBar();
            bar.Dock = DockStyle.Bottom;
            bar.Height = 4;
            bar.Style = ProgressBarStyle.Marquee;
            bar.MarqueeAnimationSpeed = 28;

            footer.Controls.Add(statusLabel);
            this.Controls.Add(footer);
            this.Controls.Add(pic);
            this.Controls.Add(bar);
        }

        public void SetStatus(string text)
        {
            if (this.IsDisposed) return;
            if (this.InvokeRequired)
            {
                try { this.BeginInvoke((Action)(delegate { SetStatus(text); })); } catch { }
                return;
            }
            statusLabel.Text = text;
        }
    }

    internal static class Program
    {
        private static readonly int[] ServerPorts = new int[] { 3331, 3332, 3333 };

        [STAThread]
        private static int Main(string[] args)
        {
            try { NativeMethods.SetProcessDPIAware(); } catch { }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            string baseDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\', '/');
            string selfTestOut = null;
            bool selfTest = false;
            bool repairOptionOnly = false;
            for (int i = 0; i < args.Length; i++)
            {
                if (string.Equals(args[i], "--self-test", StringComparison.OrdinalIgnoreCase))
                {
                    selfTest = true;
                }
                else if (string.Equals(args[i], "--self-test-out", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
                {
                    selfTestOut = args[++i];
                }
                else if (string.Equals(args[i], "--repair-option", StringComparison.OrdinalIgnoreCase))
                {
                    repairOptionOnly = true;
                }
            }

            if (repairOptionOnly)
            {
                EnsureSafeOptionXml(Path.Combine(baseDir, "option.xml"));
                return 0;
            }

            if (selfTest)
            {
                return RunSelfTest(baseDir, selfTestOut);
            }

            string gameExe = Path.Combine(baseDir, "JFZR.exe");
            string configXml = Path.Combine(baseDir, "systemconfig.xml");
            string optionXml = Path.Combine(baseDir, "option.xml");
            string splashPng = Path.Combine(baseDir, "KritikaSplash.png");
            string iconIco = Path.Combine(baseDir, "Kritika.ico");
            string serDir = Path.Combine(baseDir, "ser");
            string javaExe = Path.Combine(serDir, @"runtime\bin\java.exe");
            string serverJar = Path.Combine(serDir, @"server-source\build\server.jar");
            string controlJson = Path.Combine(serDir, @"server-source\run\control.json");
            string logDir = Path.Combine(serDir, @"server-source\logs");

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
                FocusProcessWindow(existingGame);
                return 0;
            }

            bool createdNew;
            using (Mutex mutex = new Mutex(true, "Local\\KritikaOfflineLauncher_SingleInstance", out createdNew))
            {
                if (!createdNew)
                {
                    return 0;
                }

                bool startedServerByMe = false;
                Process serverProc = null;
                StreamWriter consoleOut = null;
                StreamWriter consoleErr = null;
                SplashForm splash = null;

                try
                {
                    // Show official splash immediately (<50ms) so double-clicking .lnk/.exe gives instant visual feedback.
                    splash = new SplashForm(splashPng, iconIco);
                    splash.SetStatus("正在检测本地服务端状态...");
                    splash.Show();
                    Application.DoEvents();

                    if (!IsServerReady())
                    {
                        if (!File.Exists(javaExe) || !File.Exists(serverJar))
                        {
                            CloseSplash(splash);
                            ShowError("找不到本地服务端运行时或服务端程序：\r\n" + javaExe + "\r\n" + serverJar);
                            return 2;
                        }

                        splash.SetStatus("正在启动《疾风之刃》本地服务端，请稍候...");
                        Application.DoEvents();

                        Directory.CreateDirectory(logDir);
                        consoleOut = new StreamWriter(Path.Combine(logDir, "console.log"), false, new UTF8Encoding(false));
                        consoleOut.AutoFlush = true;
                        consoleErr = new StreamWriter(Path.Combine(logDir, "console-error.log"), false, new UTF8Encoding(false));
                        consoleErr.AutoFlush = true;

                        ProcessStartInfo psi = new ProcessStartInfo();
                        psi.FileName = javaExe;
                        psi.Arguments = "-Xms256m -Xmx1024m -Dfile.encoding=UTF-8 --enable-native-access=ALL-UNNAMED " +
                            "-Djfzr.config=config.properties -Djfzr.log.dir=server-source/logs " +
                            "-Djfzr.control.file=server-source/run/control.json " +
                            "-cp \"server-source/build/server.jar;app/lib/*\" org.jfzr.Bootstrap";
                        psi.WorkingDirectory = serDir;
                        psi.UseShellExecute = false;
                        psi.CreateNoWindow = true;
                        psi.RedirectStandardOutput = true;
                        psi.RedirectStandardError = true;
                        psi.StandardOutputEncoding = Encoding.UTF8;
                        psi.StandardErrorEncoding = Encoding.UTF8;

                        object outLock = new object();
                        object errLock = new object();
                        serverProc = new Process();
                        serverProc.StartInfo = psi;
                        serverProc.OutputDataReceived += delegate(object s, DataReceivedEventArgs e)
                        {
                            if (e.Data != null)
                            {
                                lock (outLock) { try { consoleOut.WriteLine(e.Data); } catch { } }
                            }
                        };
                        serverProc.ErrorDataReceived += delegate(object s, DataReceivedEventArgs e)
                        {
                            if (e.Data != null)
                            {
                                lock (errLock) { try { consoleErr.WriteLine(e.Data); } catch { } }
                            }
                        };

                        serverProc.Start();
                        serverProc.BeginOutputReadLine();
                        serverProc.BeginErrorReadLine();
                        startedServerByMe = true;

                        DateTime deadline = DateTime.UtcNow.AddSeconds(90);
                        bool ready = false;
                        while (DateTime.UtcNow < deadline)
                        {
                            Application.DoEvents();
                            if (serverProc.HasExited)
                            {
                                CloseSplash(splash);
                                ShowError("本地服务端启动意外退出（退出码 " + serverProc.ExitCode + "）。\r\n请查看日志：" + Path.Combine(logDir, "console-error.log"));
                                return 3;
                            }
                            if (IsServerReady())
                            {
                                ready = true;
                                break;
                            }
                            Thread.Sleep(200);
                        }

                        if (!ready)
                        {
                            CloseSplash(splash);
                            TryGracefulStopServer(controlJson, serverProc);
                            ShowError("本地服务端在 90 秒内未完成端口 3331/3332/3333 就绪。\r\n请查看日志：" + Path.Combine(logDir, "server.log"));
                            return 4;
                        }
                    }

                    EnsureSafeOptionXml(optionXml);

                    if (splash != null)
                    {
                        splash.SetStatus("服务端已就绪，正在加载《疾风之刃》客户端资源...");
                        Application.DoEvents();
                    }

                    ProcessStartInfo gamePsi = new ProcessStartInfo();
                    gamePsi.FileName = gameExe;
                    gamePsi.Arguments = "--config systemconfig.xml";
                    gamePsi.WorkingDirectory = baseDir;
                    gamePsi.UseShellExecute = false;

                    Process gameProc = Process.Start(gamePsi);
                    if (gameProc == null)
                    {
                        CloseSplash(splash);
                        if (startedServerByMe) TryGracefulStopServer(controlJson, serverProc);
                        ShowError("无法拉起游戏主程序 JFZR.exe。");
                        return 5;
                    }

                    // Give JFZR.exe High priority while it parses its XML database at startup, then restore Normal once the window opens.
                    try { gameProc.PriorityClass = ProcessPriorityClass.High; } catch { }

                    if (splash != null)
                    {
                        DateTime launchStarted = DateTime.UtcNow;
                        DateTime hideDeadline = launchStarted.AddSeconds(120);
                        int lastShownSec = -1;
                        while (DateTime.UtcNow < hideDeadline && !gameProc.HasExited)
                        {
                            Application.DoEvents();
                            try
                            {
                                gameProc.Refresh();
                                IntPtr hWnd = gameProc.MainWindowHandle;
                                if (hWnd != IntPtr.Zero && NativeMethods.IsWindowVisible(hWnd))
                                {
                                    break;
                                }
                            }
                            catch { }
                            int elapsed = (int)(DateTime.UtcNow - launchStarted).TotalSeconds;
                            if (elapsed != lastShownSec && elapsed >= 1)
                            {
                                lastShownSec = elapsed;
                                splash.SetStatus(string.Format("正在加载《疾风之刃》客户端资源（已用时 {0} 秒，请稍候）...", elapsed));
                            }
                            Thread.Sleep(150);
                        }
                        try { if (!gameProc.HasExited) gameProc.PriorityClass = ProcessPriorityClass.Normal; } catch { }
                        CloseSplash(splash);
                        splash = null;
                    }

                    if (startedServerByMe)
                    {
                        gameProc.WaitForExit();
                        TryGracefulStopServer(controlJson, serverProc);
                    }

                    return 0;
                }
                catch (Exception ex)
                {
                    CloseSplash(splash);
                    if (startedServerByMe) TryGracefulStopServer(controlJson, serverProc);
                    ShowError("启动《疾风之刃》时发生异常：\r\n" + ex.Message);
                    return 9;
                }
                finally
                {
                    CloseSplash(splash);
                    if (consoleOut != null) { try { consoleOut.Dispose(); } catch { } }
                    if (consoleErr != null) { try { consoleErr.Dispose(); } catch { } }
                    if (serverProc != null) { try { serverProc.Dispose(); } catch { } }
                }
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

            bool filesOk = File.Exists(gameExe) && File.Exists(configXml) && File.Exists(javaExe) && File.Exists(serverJar);
            bool portsReady = IsServerReady();
            bool pingOk = SendControlVerb(controlJson, "PING");
            string optionStatus = CheckOptionXmlReadOnly(optionXml);
            bool gameRunning = FindRunningGame(gameExe) != null;

            string report = string.Format(
                "{{\r\n" +
                "  \"self_test\": true,\r\n" +
                "  \"files_ok\": {0},\r\n" +
                "  \"splash_exists\": {1},\r\n" +
                "  \"icon_exists\": {2},\r\n" +
                "  \"ports_3331_3333_ready\": {3},\r\n" +
                "  \"control_ping_ok\": {4},\r\n" +
                "  \"option_xml\": \"{5}\",\r\n" +
                "  \"game_currently_running\": {6}\r\n" +
                "}}",
                filesOk ? "true" : "false",
                File.Exists(splashPng) ? "true" : "false",
                File.Exists(iconIco) ? "true" : "false",
                portsReady ? "true" : "false",
                pingOk ? "true" : "false",
                optionStatus,
                gameRunning ? "true" : "false");

            if (!string.IsNullOrEmpty(outPath))
            {
                File.WriteAllText(outPath, report, Encoding.UTF8);
            }
            return filesOk ? 0 : 1;
        }

        private static string CheckOptionXmlReadOnly(string path)
        {
            if (!File.Exists(path)) return "missing";
            try
            {
                byte[] bytes = File.ReadAllBytes(path);
                if (bytes.Length < 2 || bytes[0] != 0xFF || bytes[1] != 0xFE) return "non_utf16le_bom";
                string text = Encoding.Unicode.GetString(bytes, 2, bytes.Length - 2);
                XmlDocument doc = new XmlDocument();
                doc.XmlResolver = null;
                doc.LoadXml(text);
                XmlNode opt = doc.SelectSingleNode("/allm/Option");
                if (opt == null) return "missing_option_node";
                XmlElement res = opt.SelectSingleNode("Resolution") as XmlElement;
                XmlElement mode = opt.SelectSingleNode("ScreenMode") as XmlElement;
                if (res == null || mode == null) return "missing_display_nodes";
                return "valid:" + res.GetAttribute("value") + ":mode=" + mode.GetAttribute("value");
            }
            catch
            {
                return "invalid_xml";
            }
        }

        private static void GetLogicalScreenMetrics(out int logicalBoundsW, out int logicalBoundsH, out int logicalWorkW, out int logicalWorkH)
        {
            Rectangle bounds = Screen.PrimaryScreen.Bounds;
            Rectangle work = Screen.PrimaryScreen.WorkingArea;
            float dpiX = 96.0f;
            float dpiY = 96.0f;
            try
            {
                using (Graphics g = Graphics.FromHwnd(IntPtr.Zero))
                {
                    if (g.DpiX > 0.0f) dpiX = g.DpiX;
                    if (g.DpiY > 0.0f) dpiY = g.DpiY;
                }
            }
            catch { }
            // JFZR.exe is DPI-unaware, so its windowed Resolution must be expressed in 96-DPI logical pixels
            // to avoid overflowing the monitor when Windows desktop scaling (>100%) is active.
            logicalBoundsW = Math.Max(640, (int)Math.Round(bounds.Width * 96.0 / dpiX));
            logicalBoundsH = Math.Max(480, (int)Math.Round(bounds.Height * 96.0 / dpiY));
            logicalWorkW = Math.Max(640, (int)Math.Round(work.Width * 96.0 / dpiX));
            logicalWorkH = Math.Max(480, (int)Math.Round(work.Height * 96.0 / dpiY));
        }

        private static void PickStandardSafeResolution(int logicalWorkW, int logicalWorkH, out int safeW, out int safeH)
        {
            // Pick the largest hardware-enumerated 32-bit display mode that fits inside the logical working area
            // (e.g. 1920x1080 on a 2560x1440@125% desktop) so JFZR.exe's D3D9 screenmode validator never rejects it.
            int bestW = 0;
            int bestH = 0;
            try
            {
                NativeMethods.DEVMODE dm = new NativeMethods.DEVMODE();
                dm.dmSize = (short)Marshal.SizeOf(typeof(NativeMethods.DEVMODE));
                for (int modeIdx = 0; NativeMethods.EnumDisplaySettings(null, modeIdx, ref dm); modeIdx++)
                {
                    if (dm.dmBitsPerPel == 32 &&
                        dm.dmPelsWidth >= 1024 && dm.dmPelsHeight >= 700 &&
                        dm.dmPelsWidth <= logicalWorkW && dm.dmPelsHeight <= logicalWorkH)
                    {
                        long area = (long)dm.dmPelsWidth * (long)dm.dmPelsHeight;
                        long bestArea = (long)bestW * (long)bestH;
                        if (area > bestArea)
                        {
                            bestW = dm.dmPelsWidth;
                            bestH = dm.dmPelsHeight;
                        }
                    }
                }
            }
            catch { }

            if (bestW >= 1024 && bestH >= 700)
            {
                safeW = bestW;
                safeH = bestH;
                return;
            }
            safeW = Math.Max(1024, Math.Min(1280, logicalWorkW - 16));
            safeH = Math.Max(700, Math.Min(720, logicalWorkH - 40));
        }

        private static bool IsEnumeratedDisplayMode(int w, int h)
        {
            try
            {
                NativeMethods.DEVMODE dm = new NativeMethods.DEVMODE();
                dm.dmSize = (short)Marshal.SizeOf(typeof(NativeMethods.DEVMODE));
                for (int modeIdx = 0; NativeMethods.EnumDisplaySettings(null, modeIdx, ref dm); modeIdx++)
                {
                    if (dm.dmBitsPerPel == 32 && dm.dmPelsWidth == w && dm.dmPelsHeight == h)
                    {
                        return true;
                    }
                }
            }
            catch { }
            return false;
        }

        private static void EnsureSafeOptionXml(string path)
        {
            int logicalBoundsW, logicalBoundsH, logicalWorkW, logicalWorkH;
            GetLogicalScreenMetrics(out logicalBoundsW, out logicalBoundsH, out logicalWorkW, out logicalWorkH);
            int safeW, safeH;
            PickStandardSafeResolution(logicalWorkW, logicalWorkH, out safeW, out safeH);

            if (File.Exists(path))
            {
                try
                {
                    byte[] raw = File.ReadAllBytes(path);
                    if (raw.Length >= 2 && raw[0] == 0xFF && raw[1] == 0xFE)
                    {
                        string text = Encoding.Unicode.GetString(raw, 2, raw.Length - 2);
                        XmlDocument doc = new XmlDocument();
                        doc.PreserveWhitespace = true;
                        doc.XmlResolver = null;
                        XmlReaderSettings rs = new XmlReaderSettings();
                        rs.DtdProcessing = DtdProcessing.Prohibit;
                        rs.XmlResolver = null;
                        rs.MaxCharactersInDocument = 33554432;
                        using (StringReader sr = new StringReader(text))
                        using (XmlReader xr = XmlReader.Create(sr, rs))
                        {
                            doc.Load(xr);
                        }
                        XmlNode opt = doc.SelectSingleNode("/allm/Option");
                        if (opt != null)
                        {
                            XmlElement res = opt.SelectSingleNode("Resolution") as XmlElement;
                            XmlElement mode = opt.SelectSingleNode("ScreenMode") as XmlElement;
                            if (res != null && mode != null &&
                                string.Equals(res.GetAttribute("type"), "int2", StringComparison.Ordinal) &&
                                string.Equals(mode.GetAttribute("type"), "uint32", StringComparison.Ordinal))
                            {
                                Match m = Regex.Match(res.GetAttribute("value"), @"\(\s*(\d+)\s*,\s*(\d+)\s*\)");
                                int w, h;
                                if (m.Success && int.TryParse(m.Groups[1].Value, out w) && int.TryParse(m.Groups[2].Value, out h))
                                {
                                    if (w >= 1024 && h >= 700 && w <= logicalBoundsW && h <= logicalBoundsH && IsEnumeratedDisplayMode(w, h))
                                    {
                                        return; // Already valid standard D3D9 resolution within logical desktop bounds.
                                    }
                                }
                            }
                            if (res == null)
                            {
                                res = doc.CreateElement("Resolution");
                                opt.AppendChild(res);
                            }
                            if (mode == null)
                            {
                                mode = doc.CreateElement("ScreenMode");
                                opt.AppendChild(mode);
                            }
                            res.SetAttribute("type", "int2");
                            res.SetAttribute("value", string.Format("({0}, {1} )", safeW, safeH));
                            mode.SetAttribute("type", "uint32");
                            mode.SetAttribute("value", "0");
                            WriteUtf16LeXml(path, doc);
                            return;
                        }
                    }
                }
                catch { }
            }

            // Missing or unparseable option.xml: create minimal safe windowed UTF-16LE option.xml
            string minimal = string.Format(
                "<allm version=\"(0,0)\">\r\n" +
                "    <Option type=\"Option\" version=\"(1,0)\">\r\n" +
                "        <Resolution type=\"int2\" value=\"({0}, {1} )\" />\r\n" +
                "        <ScreenMode type=\"uint32\" value=\"0\" />\r\n" +
                "    </Option>\r\n" +
                "</allm>\r\n", safeW, safeH);
            File.WriteAllText(path, minimal, new UnicodeEncoding(false, true));
        }

        private static void WriteUtf16LeXml(string path, XmlDocument doc)
        {
            string tmp = Path.Combine(Path.GetDirectoryName(path), ".option-" + Guid.NewGuid().ToString("N") + ".tmp");
            XmlWriterSettings settings = new XmlWriterSettings();
            settings.Encoding = new UnicodeEncoding(false, true);
            settings.Indent = false;
            settings.NewLineHandling = NewLineHandling.None;
            settings.OmitXmlDeclaration = !(doc.FirstChild is XmlDeclaration);
            try
            {
                using (XmlWriter xw = XmlWriter.Create(tmp, settings))
                {
                    doc.Save(xw);
                }
                if (File.Exists(path))
                {
                    File.Replace(tmp, path, null);
                }
                else
                {
                    File.Move(tmp, path);
                }
            }
            finally
            {
                if (File.Exists(tmp)) { try { File.Delete(tmp); } catch { } }
            }
        }

        private static bool IsPortListening(int port)
        {
            try
            {
                using (TcpClient tcp = new TcpClient())
                {
                    IAsyncResult ar = tcp.BeginConnect("127.0.0.1", port, null, null);
                    if (!ar.AsyncWaitHandle.WaitOne(250, false)) return false;
                    tcp.EndConnect(ar);
                    return tcp.Connected;
                }
            }
            catch
            {
                return false;
            }
        }

        private static bool IsServerReady()
        {
            for (int i = 0; i < ServerPorts.Length; i++)
            {
                if (!IsPortListening(ServerPorts[i])) return false;
            }
            return true;
        }

        private static bool SendControlVerb(string controlJsonPath, string verb)
        {
            if (!File.Exists(controlJsonPath)) return false;
            try
            {
                string json = File.ReadAllText(controlJsonPath, Encoding.UTF8);
                Match pm = Regex.Match(json, "\"port\"\\s*:\\s*(\\d+)");
                Match tm = Regex.Match(json, "\"token\"\\s*:\\s*\"([^\"]+)\"");
                Match idm = Regex.Match(json, "\"pid\"\\s*:\\s*(\\d+)");
                if (!pm.Success || !tm.Success || !idm.Success) return false;
                int port = int.Parse(pm.Groups[1].Value);
                string token = tm.Groups[1].Value;
                string pid = idm.Groups[1].Value;

                using (TcpClient tcp = new TcpClient())
                {
                    IAsyncResult ar = tcp.BeginConnect("127.0.0.1", port, null, null);
                    if (!ar.AsyncWaitHandle.WaitOne(1500, false)) return false;
                    tcp.EndConnect(ar);
                    using (NetworkStream ns = tcp.GetStream())
                    {
                        ns.ReadTimeout = 2000;
                        byte[] payload = Encoding.ASCII.GetBytes(verb + " " + token + "\n");
                        ns.Write(payload, 0, payload.Length);
                        using (StreamReader sr = new StreamReader(ns, Encoding.ASCII))
                        {
                            string line = sr.ReadLine();
                            return string.Equals(line, "OK " + pid, StringComparison.Ordinal);
                        }
                    }
                }
            }
            catch
            {
                return false;
            }
        }

        private static void TryGracefulStopServer(string controlJsonPath, Process serverProc)
        {
            SendControlVerb(controlJsonPath, "STOP");
            if (serverProc != null)
            {
                try
                {
                    if (!serverProc.HasExited)
                    {
                        serverProc.WaitForExit(15000);
                    }
                }
                catch { }
            }
        }

        private static Process FindRunningGame(string expectedExePath)
        {
            string full = Path.GetFullPath(expectedExePath);
            Process[] list = Process.GetProcessesByName("JFZR");
            Process found = null;
            for (int i = 0; i < list.Length; i++)
            {
                bool matched = false;
                try
                {
                    if (found == null && !list[i].HasExited && list[i].Threads.Count > 0)
                    {
                        string procPath = list[i].MainModule.FileName;
                        if (string.Equals(Path.GetFullPath(procPath), full, StringComparison.OrdinalIgnoreCase))
                        {
                            found = list[i];
                            matched = true;
                        }
                    }
                }
                catch { }
                if (!matched)
                {
                    try { list[i].Dispose(); } catch { }
                }
            }
            return found;
        }

        private static void FocusProcessWindow(Process proc)
        {
            try
            {
                proc.Refresh();
                IntPtr h = proc.MainWindowHandle;
                if (h != IntPtr.Zero)
                {
                    if (NativeMethods.IsIconic(h)) NativeMethods.ShowWindow(h, NativeMethods.SW_RESTORE);
                    NativeMethods.SetForegroundWindow(h);
                }
            }
            catch { }
        }

        private static void CloseSplash(SplashForm splash)
        {
            if (splash != null && !splash.IsDisposed)
            {
                try { splash.Close(); splash.Dispose(); } catch { }
            }
        }

        private static void ShowError(string message)
        {
            MessageBox.Show(message, "疾风之刃 单机版", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }
}
