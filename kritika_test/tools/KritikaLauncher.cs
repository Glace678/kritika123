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
using Microsoft.Win32;

[assembly: AssemblyTitle("疾风之刃 单机版")]
[assembly: AssemblyDescription("《疾风之刃》本地单机版一键启动程序 (P5 高刷/大小核亲和/DXVK/32位内存守护版)")]
[assembly: AssemblyProduct("疾风之刃")]
[assembly: AssemblyVersion("5.0.0.0")]
[assembly: AssemblyFileVersion("5.0.0.0")]

namespace KritikaOfflineLauncher
{
    internal static class NativeMethods
    {
        public const int SW_RESTORE = 9;
        public const int RelationProcessorCore = 0;
        public const int ERROR_INSUFFICIENT_BUFFER = 122;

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

        [StructLayout(LayoutKind.Sequential)]
        public struct MEMORYSTATUSEX
        {
            public uint dwLength;
            public uint dwMemoryLoad;
            public ulong ullTotalPhys;
            public ulong ullAvailPhys;
            public ulong ullTotalPageFile;
            public ulong ullAvailPageFile;
            public ulong ullTotalVirtual;
            public ulong ullAvailVirtual;
            public ulong ullAvailExtendedVirtual;
        }

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern bool GlobalMemoryStatusEx(ref MEMORYSTATUSEX lpBuffer);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern bool GetLogicalProcessorInformationEx(
            int relationshipType,
            IntPtr buffer,
            ref uint returnedLength);

        [StructLayout(LayoutKind.Sequential)]
        public struct PROCESS_MEMORY_COUNTERS_EX
        {
            public uint cb;
            public uint PageFaultCount;
            public UIntPtr PeakWorkingSetSize;
            public UIntPtr WorkingSetSize;
            public UIntPtr QuotaPeakPagedPoolUsage;
            public UIntPtr QuotaPagedPoolUsage;
            public UIntPtr QuotaPeakNonPagedPoolUsage;
            public UIntPtr QuotaNonPagedPoolUsage;
            public UIntPtr PagefileUsage;
            public UIntPtr PeakPagefileUsage;
            public UIntPtr PrivateUsage;
        }

        [DllImport("psapi.dll", SetLastError = true)]
        public static extern bool GetProcessMemoryInfo(
            IntPtr hProcess,
            out PROCESS_MEMORY_COUNTERS_EX counters,
            uint cb);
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

    internal sealed class HardwareSnapshot
    {
        public string CpuName = "Unknown";
        public string GpuName = "Unknown";
        public int PCores;
        public int ECores;
        public int LogicalThreads;
        public bool IsHybridCpu;
        public ulong PCoreAffinityMask;
        public ulong SystemAffinityMask;
        public long RamMiB;
        public long VramMiB;
        public int RefreshHz;
        public string RecommendedP5Profile = "p5/tier3-esports-144hz";
        public string RecommendedRenderer = "native";
    }

    internal static class HardwareTopologyProbe
    {
        private const string CpuRegKey = @"HARDWARE\DESCRIPTION\System\CentralProcessor\0";
        private const string DisplayClassKey = @"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}";

        public static HardwareSnapshot Probe(int desktopRefreshHz)
        {
            HardwareSnapshot snap = new HardwareSnapshot();
            snap.RefreshHz = desktopRefreshHz;
            snap.LogicalThreads = Math.Max(1, Environment.ProcessorCount);
            snap.CpuName = ReadCpuName();
            ProbeGpuRegistry(out snap.GpuName, out snap.VramMiB);
            snap.RamMiB = ReadTotalRamMiB();
            ProbeCoreTopology(snap);
            RecommendTier(snap);
            return snap;
        }

        private static string ReadCpuName()
        {
            try
            {
                using (RegistryKey key = Registry.LocalMachine.OpenSubKey(CpuRegKey, false))
                {
                    if (key != null)
                    {
                        object val = key.GetValue("ProcessorNameString");
                        if (val != null)
                        {
                            string s = val.ToString().Trim();
                            if (s.Length > 0) return s;
                        }
                    }
                }
            }
            catch { }
            return "x86_64 Processor";
        }

        private static long ReadTotalRamMiB()
        {
            try
            {
                NativeMethods.MEMORYSTATUSEX mem = new NativeMethods.MEMORYSTATUSEX();
                mem.dwLength = (uint)Marshal.SizeOf(typeof(NativeMethods.MEMORYSTATUSEX));
                if (NativeMethods.GlobalMemoryStatusEx(ref mem) && mem.ullTotalPhys > 0)
                {
                    return (long)(mem.ullTotalPhys / (1024UL * 1024UL));
                }
            }
            catch { }
            return 8192L;
        }

        private static void ProbeGpuRegistry(out string bestName, out long bestVramMiB)
        {
            bestName = "Unknown D3D9 Adapter";
            bestVramMiB = 0;
            try
            {
                using (RegistryKey cls = Registry.LocalMachine.OpenSubKey(DisplayClassKey, false))
                {
                    if (cls == null) return;
                    string[] subs = cls.GetSubKeyNames();
                    for (int i = 0; i < subs.Length; i++)
                    {
                        if (!Regex.IsMatch(subs[i], @"^\d{4}\z", RegexOptions.CultureInvariant)) continue;
                        using (RegistryKey sub = cls.OpenSubKey(subs[i], false))
                        {
                            if (sub == null) continue;
                            object descObj = sub.GetValue("DriverDesc");
                            string desc = descObj == null ? "" : descObj.ToString().Trim();
                            if (desc.Length == 0) continue;
                            if (desc.IndexOf("Basic Render", StringComparison.OrdinalIgnoreCase) >= 0 ||
                                desc.IndexOf("Remote", StringComparison.OrdinalIgnoreCase) >= 0) continue;
                            long vramBytes = ReadRegistryMemoryBytes(sub.GetValue("HardwareInformation.qwMemorySize"));
                            if (vramBytes <= 0)
                                vramBytes = ReadRegistryMemoryBytes(sub.GetValue("HardwareInformation.MemorySize"));
                            long vramMiB = vramBytes > 0 ? (vramBytes / (1024L * 1024L)) : 0L;
                            if (vramMiB > bestVramMiB || bestName == "Unknown D3D9 Adapter")
                            {
                                bestName = desc;
                                bestVramMiB = vramMiB;
                            }
                        }
                    }
                }
            }
            catch { }
        }

        private static long ReadRegistryMemoryBytes(object raw)
        {
            if (raw == null) return 0L;
            if (raw is long) return (long)raw;
            if (raw is ulong) return (long)((ulong)raw);
            if (raw is int) return (long)(uint)((int)raw);
            if (raw is uint) return (long)((uint)raw);
            byte[] bytes = raw as byte[];
            if (bytes != null)
            {
                if (bytes.Length >= 8) return BitConverter.ToInt64(bytes, 0);
                if (bytes.Length >= 4) return (long)BitConverter.ToUInt32(bytes, 0);
            }
            return 0L;
        }

        private static int CountBits(ulong mask)
        {
            int count = 0;
            ulong v = mask;
            while (v != 0)
            {
                v &= (v - 1UL);
                count++;
            }
            return count;
        }

        private static void ProbeCoreTopology(HardwareSnapshot snap)
        {
            int bits = Math.Min(32, Math.Max(1, snap.LogicalThreads));
            ulong fallbackMask = bits == 32 ? 0xFFFFFFFFUL : ((1UL << bits) - 1UL);
            snap.SystemAffinityMask = fallbackMask;
            snap.PCoreAffinityMask = fallbackMask;

            IntPtr buffer = IntPtr.Zero;
            try
            {
                uint length = 0;
                NativeMethods.GetLogicalProcessorInformationEx(NativeMethods.RelationProcessorCore, IntPtr.Zero, ref length);
                if (length == 0 || Marshal.GetLastWin32Error() != NativeMethods.ERROR_INSUFFICIENT_BUFFER)
                {
                    snap.PCores = Math.Max(1, snap.LogicalThreads / 2);
                    snap.ECores = 0;
                    return;
                }
                buffer = Marshal.AllocHGlobal((int)length);
                if (!NativeMethods.GetLogicalProcessorInformationEx(NativeMethods.RelationProcessorCore, buffer, ref length))
                {
                    snap.PCores = Math.Max(1, snap.LogicalThreads / 2);
                    snap.ECores = 0;
                    return;
                }

                List<ulong> coreMasks = new List<ulong>();
                List<byte> effClasses = new List<byte>();
                List<int> threadCounts = new List<int>();
                byte minEff = 255;
                byte maxEff = 0;
                ulong unionMask = 0UL;

                int minCoreRecSize = IntPtr.Size == 4 ? 38 : 42;
                long offset = 0;
                while (offset + minCoreRecSize <= (long)length)
                {
                    IntPtr cur = new IntPtr(buffer.ToInt64() + offset);
                    int rel = Marshal.ReadInt32(cur, 0);
                    int size = Marshal.ReadInt32(cur, 4);
                    if (size < minCoreRecSize || offset + size > (long)length) break;
                    if (rel == NativeMethods.RelationProcessorCore)
                    {
                        byte eff = Marshal.ReadByte(cur, 9);
                        short groupCount = Marshal.ReadInt16(cur, 30);
                        if (groupCount >= 1)
                        {
                            ulong mask;
                            short group;
                            if (IntPtr.Size == 4)
                            {
                                mask = (ulong)(uint)Marshal.ReadInt32(cur, 32);
                                group = Marshal.ReadInt16(cur, 36);
                            }
                            else
                            {
                                mask = (ulong)Marshal.ReadInt64(cur, 32) & 0xFFFFFFFFUL;
                                group = Marshal.ReadInt16(cur, 40);
                            }
                            if (group == 0 && mask != 0UL)
                            {
                                coreMasks.Add(mask);
                                effClasses.Add(eff);
                                threadCounts.Add(CountBits(mask));
                                unionMask |= mask;
                                if (eff < minEff) minEff = eff;
                                if (eff > maxEff) maxEff = eff;
                            }
                        }
                    }
                    offset += size;
                }

                if (coreMasks.Count == 0)
                {
                    snap.PCores = Math.Max(1, snap.LogicalThreads / 2);
                    snap.ECores = 0;
                    return;
                }

                snap.SystemAffinityMask = unionMask;
                if (maxEff > minEff)
                {
                    // Official Win32 heterogenous core reporting: higher EfficiencyClass == P-Core (Intel 12-14th Gen)
                    ulong pMask = 0UL;
                    int pCount = 0;
                    int eCount = 0;
                    for (int i = 0; i < coreMasks.Count; i++)
                    {
                        if (effClasses[i] == maxEff)
                        {
                            pMask |= coreMasks[i];
                            pCount++;
                        }
                        else
                        {
                            eCount++;
                        }
                    }
                    if (pCount > 0 && pMask != 0UL)
                    {
                        snap.PCores = pCount;
                        snap.ECores = eCount;
                        snap.IsHybridCpu = eCount > 0;
                        snap.PCoreAffinityMask = pMask;
                        return;
                    }
                }

                // Secondary hybrid heuristic for older OS builds: mixed SMT (2-thread P-Cores + 1-thread E-Cores)
                int multiThreadCores = 0;
                int singleThreadCores = 0;
                ulong smtMask = 0UL;
                for (int i = 0; i < coreMasks.Count; i++)
                {
                    if (threadCounts[i] >= 2)
                    {
                        multiThreadCores++;
                        smtMask |= coreMasks[i];
                    }
                    else
                    {
                        singleThreadCores++;
                    }
                }
                if (multiThreadCores > 0 && singleThreadCores > 0)
                {
                    snap.PCores = multiThreadCores;
                    snap.ECores = singleThreadCores;
                    snap.IsHybridCpu = true;
                    snap.PCoreAffinityMask = smtMask;
                    return;
                }

                snap.PCores = coreMasks.Count;
                snap.ECores = 0;
                snap.IsHybridCpu = false;
                snap.PCoreAffinityMask = unionMask;
            }
            catch
            {
                snap.PCores = Math.Max(1, snap.LogicalThreads / 2);
                snap.ECores = 0;
            }
            finally
            {
                if (buffer != IntPtr.Zero) Marshal.FreeHGlobal(buffer);
            }
        }

        private static void RecommendTier(HardwareSnapshot snap)
        {
            string gpuLow = (snap.GpuName == null ? "" : snap.GpuName).ToLowerInvariant();
            bool isVegaIgpu = Regex.IsMatch(gpuLow, @"\bvega\s*(3|6|7|8|10|11)\b", RegexOptions.CultureInvariant) ||
                gpuLow.Contains("radeon(tm) graphics") || gpuLow.Contains("radeon graphics");
            bool isIgpu = (snap.VramMiB > 0 && snap.VramMiB <= 2560L) ||
                gpuLow.Contains("uhd") || gpuLow.Contains("iris") || isVegaIgpu ||
                gpuLow.Contains("680m") || gpuLow.Contains("780m") || gpuLow.Contains("890m") ||
                gpuLow.Contains("apu") || gpuLow.Contains("steam deck");
            bool isHighTierRtx = Regex.IsMatch(gpuLow, @"\brtx\s*(30|40|50)(60|70|80|90)\b", RegexOptions.CultureInvariant);
            bool isIntelArc = Regex.IsMatch(gpuLow, @"\barc(?:\(tm\))?\s", RegexOptions.CultureInvariant);
            int hz = snap.RefreshHz > 0 ? snap.RefreshHz : 60;
            long tier5MinVramMiB = isHighTierRtx ? 7500L : 9800L;

            if (isIgpu || snap.RamMiB < 11500L || hz < 90)
            {
                snap.RecommendedP5Profile = "p5/tier1-handheld-60hz";
            }
            else if (hz < 138 || (snap.VramMiB > 0 && snap.VramMiB < 5800L) || snap.PCores < 4)
            {
                snap.RecommendedP5Profile = "p5/tier2-mainstream-120hz";
            }
            else if (hz < 160 || (snap.VramMiB > 0 && snap.VramMiB < 7500L) || snap.PCores < 6)
            {
                snap.RecommendedP5Profile = "p5/tier3-esports-144hz";
            }
            else if (hz < 220 || (snap.VramMiB > 0 && snap.VramMiB < tier5MinVramMiB) || snap.RamMiB < 23500L || snap.PCores < 8)
            {
                snap.RecommendedP5Profile = "p5/tier4-highrefresh-165hz";
            }
            else
            {
                snap.RecommendedP5Profile = "p5/tier5-flagship-240hz";
            }

            bool dxvkGood = (!isIgpu && snap.VramMiB >= 5800L && hz >= 144) || isIntelArc;
            snap.RecommendedRenderer = dxvkGood ? "dxvk" : "native";
        }
    }

    internal static class DxvkManager
    {
        private const string MarkerFile = ".p5-dxvk-active.json";
        private const string ConfBackupFile = "dxvk.conf.p5-native.bak";

        public static bool IsDxvkActive(string baseDir)
        {
            return File.Exists(Path.Combine(baseDir, MarkerFile)) &&
                   File.Exists(Path.Combine(baseDir, "d3d9.dll"));
        }

        public static string LocateStagedDxvkDll(string baseDir)
        {
            string[] candidates = new string[]
            {
                Path.Combine(baseDir, @"dxvk\x32\d3d9.dll"),
                Path.Combine(baseDir, @"profiles\p5\dxvk\x32\d3d9.dll"),
                Path.Combine(baseDir, "d3d9.dll.dxvk")
            };
            for (int i = 0; i < candidates.Length; i++)
            {
                if (File.Exists(candidates[i])) return candidates[i];
            }
            return null;
        }

        private static void EnsureX86PeDll(string dllPath)
        {
            FileInfo info = new FileInfo(dllPath);
            if (!info.Exists || info.Length < 4096 || info.Length > 64L * 1024 * 1024)
                throw new IOException("DXVK d3d9.dll 文件缺失或大小异常：" + dllPath);
            if ((info.Attributes & FileAttributes.ReparsePoint) != 0)
                throw new IOException("拒绝重解析点类型的 d3d9.dll。");
            using (FileStream fs = File.OpenRead(dllPath))
            using (BinaryReader br = new BinaryReader(fs))
            {
                if (br.ReadUInt16() != 0x5A4D) throw new FormatException("d3d9.dll 不是有效的 MZ/PE 镜像。");
                fs.Position = 0x3C;
                uint peOffset = br.ReadUInt32();
                if (peOffset + 24 > fs.Length) throw new FormatException("d3d9.dll PE 偏移损坏。");
                fs.Position = peOffset;
                if (br.ReadUInt32() != 0x00004550) throw new FormatException("d3d9.dll 缺少 PE 签名。");
                ushort machine = br.ReadUInt16();
                if (machine != 0x014C)
                    throw new FormatException("JFZR.exe 为 32 位 x86 进程，检测到非 x86 (0x014C) 的 d3d9.dll；请放入 DXVK x32/d3d9.dll。");
            }
        }

        private static string ComputeSha256(string path)
        {
            using (SHA256 sha = SHA256.Create())
            using (FileStream fs = File.OpenRead(path))
            {
                return BitConverter.ToString(sha.ComputeHash(fs)).Replace("-", "").ToLowerInvariant();
            }
        }

        private static string RenderDxvkConf(string templateText, int targetFps, bool highDpiAware)
        {
            string confText = templateText;
            if (targetFps > 0)
            {
                if (Regex.IsMatch(confText, @"(?m)^d3d9\.maxFrameRate\s*="))
                {
                    confText = Regex.Replace(
                        confText,
                        @"(?m)^d3d9\.maxFrameRate\s*=\s*\d+",
                        "d3d9.maxFrameRate = " + targetFps.ToString(CultureInfo.InvariantCulture));
                }
                else
                {
                    confText = confText.TrimEnd('\r', '\n') + "\r\nd3d9.maxFrameRate = " +
                        targetFps.ToString(CultureInfo.InvariantCulture) + "\r\n";
                }
            }
            if (highDpiAware)
            {
                if (Regex.IsMatch(confText, @"(?m)^d3d9\.dpiAware\s*="))
                {
                    confText = Regex.Replace(confText, @"(?m)^d3d9\.dpiAware\s*=\s*\S+", "d3d9.dpiAware = True");
                }
                else
                {
                    confText = confText.TrimEnd('\r', '\n') + "\r\nd3d9.dpiAware = True\r\n";
                }
            }
            return confText;
        }

        private static string FormatReceipt(string dllHash, string confHash)
        {
            return string.Format(
                CultureInfo.InvariantCulture,
                "{{\r\n  \"managed_by\": \"KritikaLauncher.v5\",\r\n  \"d3d9_sha256\": \"{0}\",\r\n  \"dxvk_conf_sha256\": \"{1}\"\r\n}}\r\n",
                dllHash,
                confHash);
        }

        public static void RefreshActiveConfig(string baseDir, int targetFps, bool highDpiAware)
        {
            if (!IsDxvkActive(baseDir)) return;
            if (targetFps <= 0 && !highDpiAware) return;

            string dstDll = Path.Combine(baseDir, "d3d9.dll");
            string dstConf = Path.Combine(baseDir, "dxvk.conf");
            string marker = Path.Combine(baseDir, MarkerFile);
            string templateConf = Path.Combine(baseDir, @"profiles\p5\dxvk.conf");

            try
            {
                string markerText = File.ReadAllText(marker, Encoding.UTF8);
                Match mDll = Regex.Match(markerText, "\"d3d9_sha256\"\\s*:\\s*\"([0-9a-f]{64})\"");
                Match mConf = Regex.Match(markerText, "\"dxvk_conf_sha256\"\\s*:\\s*\"([0-9a-f]{64})\"");
                if (File.Exists(dstConf) && mConf.Success && ComputeSha256(dstConf) != mConf.Groups[1].Value)
                {
                    // Preserve user-customized dxvk.conf untouched
                    return;
                }
                string sourceText = File.Exists(templateConf)
                    ? File.ReadAllText(templateConf, Encoding.UTF8)
                    : (File.Exists(dstConf) ? File.ReadAllText(dstConf, Encoding.UTF8) : null);
                if (sourceText == null) return;

                string updatedText = RenderDxvkConf(sourceText, targetFps, highDpiAware);
                File.WriteAllText(dstConf, updatedText, new UTF8Encoding(false));
                string dllHash = mDll.Success ? mDll.Groups[1].Value : ComputeSha256(dstDll);
                string confHash = ComputeSha256(dstConf);
                File.WriteAllText(marker, FormatReceipt(dllHash, confHash), new UTF8Encoding(false));
            }
            catch { }
        }

        public static void ApplyMode(string baseDir, string mode, int targetFps, bool highDpiAware)
        {
            if (string.IsNullOrEmpty(mode) || mode == "keep") return;
            if (mode == "native")
            {
                RollbackToNative(baseDir);
                return;
            }
            if (mode != "dxvk") throw new ArgumentException("未知渲染后端模式：" + mode);

            string dstDll = Path.Combine(baseDir, "d3d9.dll");
            string dstConf = Path.Combine(baseDir, "dxvk.conf");
            string marker = Path.Combine(baseDir, MarkerFile);
            string templateConf = Path.Combine(baseDir, @"profiles\p5\dxvk.conf");
            bool hadMarkerBefore = File.Exists(marker);

            if (File.Exists(dstDll) && !hadMarkerBefore)
            {
                throw new IOException("客户端目录已存在非启动器托管的 d3d9.dll；为保护用户文件，拒绝覆盖。");
            }

            string srcDll = File.Exists(dstDll) && hadMarkerBefore ? dstDll : LocateStagedDxvkDll(baseDir);
            if (srcDll == null)
            {
                throw new FileNotFoundException(
                    "未找到 32 位 DXVK 组件。请将官方 DXVK x32\\d3d9.dll 放置于 kritika_test\\dxvk\\x32\\d3d9.dll 后再启用 --renderer dxvk。");
            }
            EnsureX86PeDll(srcDll);

            bool copiedNewDll = false;
            if (!string.Equals(Path.GetFullPath(srcDll), Path.GetFullPath(dstDll), StringComparison.OrdinalIgnoreCase))
            {
                string tmpDll = dstDll + "." + Guid.NewGuid().ToString("N") + ".tmp";
                try
                {
                    File.Copy(srcDll, tmpDll, true);
                    if (File.Exists(dstDll)) File.Replace(tmpDll, dstDll, null);
                    else File.Move(tmpDll, dstDll);
                    copiedNewDll = true;
                }
                finally
                {
                    if (File.Exists(tmpDll)) { try { File.Delete(tmpDll); } catch { } }
                }
            }

            try
            {
                if (File.Exists(templateConf))
                {
                    if (File.Exists(dstConf) && !hadMarkerBefore && !File.Exists(Path.Combine(baseDir, ConfBackupFile)))
                    {
                        File.Copy(dstConf, Path.Combine(baseDir, ConfBackupFile), false);
                    }
                    string confText = RenderDxvkConf(File.ReadAllText(templateConf, Encoding.UTF8), targetFps, highDpiAware);
                    File.WriteAllText(dstConf, confText, new UTF8Encoding(false));
                }

                string dllHash = ComputeSha256(dstDll);
                string confHash = File.Exists(dstConf) ? ComputeSha256(dstConf) : "";
                File.WriteAllText(marker, FormatReceipt(dllHash, confHash), new UTF8Encoding(false));
            }
            catch
            {
                if (copiedNewDll && !hadMarkerBefore && !File.Exists(marker) && File.Exists(dstDll))
                {
                    try { File.Delete(dstDll); } catch { }
                }
                throw;
            }
        }

        public static bool RollbackToNative(string baseDir)
        {
            string dstDll = Path.Combine(baseDir, "d3d9.dll");
            string dstConf = Path.Combine(baseDir, "dxvk.conf");
            string marker = Path.Combine(baseDir, MarkerFile);
            string backupConf = Path.Combine(baseDir, ConfBackupFile);

            if (!File.Exists(marker))
            {
                return false;
            }

            string markerText = File.ReadAllText(marker, Encoding.UTF8);
            Match mDll = Regex.Match(markerText, "\"d3d9_sha256\"\\s*:\\s*\"([0-9a-f]{64})\"");
            Match mConf = Regex.Match(markerText, "\"dxvk_conf_sha256\"\\s*:\\s*\"([0-9a-f]{64})\"");
            if (File.Exists(dstDll))
            {
                if (!mDll.Success || ComputeSha256(dstDll) != mDll.Groups[1].Value)
                {
                    throw new IOException("d3d9.dll 哈希与 DXVK 托管记录不一致，拒绝自动删除以免误删用户文件。");
                }
                // Preserve binary into dxvk\x32\d3d9.dll if no staged copy exists yet, ensuring lossless re-enable
                string stageDir = Path.Combine(baseDir, @"dxvk\x32");
                string stageDll = Path.Combine(stageDir, "d3d9.dll");
                if (!File.Exists(stageDll))
                {
                    Directory.CreateDirectory(stageDir);
                    File.Copy(dstDll, stageDll, false);
                }
                File.Delete(dstDll);
            }

            if (File.Exists(dstConf))
            {
                bool confMatchesManaged = mConf.Success && ComputeSha256(dstConf) == mConf.Groups[1].Value;
                if (confMatchesManaged)
                {
                    File.Delete(dstConf);
                    if (File.Exists(backupConf))
                    {
                        File.Move(backupConf, dstConf);
                    }
                }
                else if (File.Exists(backupConf))
                {
                    string userBackup = Path.Combine(baseDir, "dxvk.conf.p5-user-edited-" + DateTime.UtcNow.ToString("yyyyMMddHHmmss", CultureInfo.InvariantCulture) + ".bak");
                    File.Move(dstConf, userBackup);
                    File.Move(backupConf, dstConf);
                }
                // Otherwise leave user-edited dxvk.conf untouched
            }
            else if (File.Exists(backupConf))
            {
                File.Move(backupConf, dstConf);
            }
            File.Delete(marker);
            return true;
        }
    }

    internal sealed class MemoryWatermarkGuard
    {
        private const long MiB = 1024L * 1024L;
        private readonly int warnMiB;
        private readonly int criticalMiB;
        private readonly long warnBytes;
        private readonly long criticalBytes;
        private readonly string logPath;
        private readonly string profileName;
        private long lastCheckMs;
        private bool softLogged;
        private bool criticalAlerted;
        public long PeakVirtualMiB;
        public long PeakWorkingSetMiB;
        public long PeakPrivateMiB;

        public MemoryWatermarkGuard(string baseDir, int criticalThresholdMiB, string activeProfile)
        {
            criticalMiB = Math.Max(2048, Math.Min(3900, criticalThresholdMiB));
            warnMiB = Math.Max(1900, criticalMiB - 205);
            criticalBytes = (long)criticalMiB * MiB;
            warnBytes = (long)warnMiB * MiB;
            logPath = Path.Combine(baseDir, "launcher-p5-memguard.log");
            profileName = activeProfile == null ? "existing" : activeProfile;
        }

        public void Poll(Process gameProc, long elapsedMs, NotifyIcon tray)
        {
            if (gameProc == null || elapsedMs - lastCheckMs < 2000L) return;
            lastCheckMs = elapsedMs;
            try
            {
                if (gameProc.HasExited) return;
                gameProc.Refresh();
                long virtRaw = gameProc.VirtualMemorySize64;
                ulong virtBytes = virtRaw < 0L ? (ulong)(virtRaw + 4294967296L) : (ulong)virtRaw;

                ulong wsBytes = 0UL;
                ulong privBytes = 0UL;
                NativeMethods.PROCESS_MEMORY_COUNTERS_EX pmc;
                if (NativeMethods.GetProcessMemoryInfo(
                    gameProc.Handle,
                    out pmc,
                    (uint)Marshal.SizeOf(typeof(NativeMethods.PROCESS_MEMORY_COUNTERS_EX))))
                {
                    wsBytes = pmc.WorkingSetSize.ToUInt64();
                    privBytes = pmc.PrivateUsage.ToUInt64();
                }
                else
                {
                    long wsRaw = gameProc.WorkingSet64;
                    long privRaw = gameProc.PrivateMemorySize64;
                    wsBytes = wsRaw < 0L ? (ulong)(wsRaw + 4294967296L) : (ulong)wsRaw;
                    privBytes = privRaw < 0L ? (ulong)(privRaw + 4294967296L) : (ulong)privRaw;
                }

                long virtMiB = (long)(virtBytes / (ulong)MiB);
                long wsMiB = (long)(wsBytes / (ulong)MiB);
                long privMiB = (long)(privBytes / (ulong)MiB);
                if (virtMiB > PeakVirtualMiB) PeakVirtualMiB = virtMiB;
                if (wsMiB > PeakWorkingSetMiB) PeakWorkingSetMiB = wsMiB;
                if (privMiB > PeakPrivateMiB) PeakPrivateMiB = privMiB;

                // Primary 32-bit VAS high-water metric is VirtualMemorySize64; keep WS/Private as secondary telemetry
                long highWater = (long)(virtBytes > 0UL ? virtBytes : Math.Max(wsBytes, privBytes));
                long highWaterMiB = highWater / MiB;
                if (!softLogged && highWater >= warnBytes)
                {
                    softLogged = true;
                    string warnTag = string.Format(CultureInfo.InvariantCulture, "WARN_{0}MIB", warnMiB);
                    AppendGuardLog(warnTag, gameProc.Id, virtMiB, wsMiB, privMiB);
                }
                if (!criticalAlerted && highWater >= criticalBytes)
                {
                    criticalAlerted = true;
                    string critTag = string.Format(CultureInfo.InvariantCulture, "CRITICAL_{0}MIB", criticalMiB);
                    AppendGuardLog(critTag, gameProc.Id, virtMiB, wsMiB, privMiB);
                    if (tray != null)
                    {
                        string title = string.Format(
                            CultureInfo.InvariantCulture,
                            "32位内存水位预警 ({0} MiB / {1:F2} GiB)",
                            criticalMiB,
                            criticalMiB / 1024.0);
                        tray.ShowBalloonTip(
                            4500,
                            title,
                            string.Format(
                                CultureInfo.InvariantCulture,
                                "JFZR.exe 32位虚拟地址空间(VAS)已达 {0} MiB (WorkingSet {1} / Private {2} MiB)，逼近 32 位 LAA 4096 MiB 碎片化上限。建议在副本结算后重启或切换低缓存档/DXVK。",
                                highWaterMiB,
                                wsMiB,
                                privMiB),
                            ToolTipIcon.Warning);
                    }
                }
            }
            catch { }
        }

        private void AppendGuardLog(string level, int pid, long virtMiB, long wsMiB, long privMiB)
        {
            try
            {
                string line = string.Format(
                    CultureInfo.InvariantCulture,
                    "{0} [{1}] PID={2} Profile={3} VirtualMiB={4} WorkingSetMiB={5} PrivateBytesMiB={6} LimitMiB={7}\r\n",
                    DateTime.UtcNow.ToString("o", CultureInfo.InvariantCulture),
                    level,
                    pid,
                    profileName,
                    virtMiB,
                    wsMiB,
                    privMiB,
                    criticalMiB);
                File.AppendAllText(logPath, line, new UTF8Encoding(false));
            }
            catch { }
        }
    }

    internal sealed class LaunchOptions
    {
        public const string Baseline = "baseline";
        public const string Existing = "existing";
        public const string Auto = "auto";

        public static readonly string[] P4Names = new string[]
        {
            "balanced-144hz", "ultra-144hz", "low-latency-physx"
        };

        public static readonly string[] P5Names = new string[]
        {
            "tier1-handheld-60hz",
            "tier2-mainstream-120hz",
            "tier3-esports-144hz",
            "tier4-highrefresh-165hz",
            "tier5-flagship-240hz"
        };

        public static readonly string[] ConsoleNames = new string[]
        {
            "dualsense-ps5-4k-tv",
            "legion-go-1600p",
            "rog-ally-1080p-120hz",
            "steam-deck-800p",
            "switch-pro-1080p",
            "xbox-wireless-4k-tv"
        };

        public bool SelfTest;
        public bool HwDetectOnly;
        public bool RollbackDxvkOnly;
        public bool RepairOnly;
        public bool UseFastOverlay;
        public bool Diagnostic;
        public string Profile = Existing;
        public string SelfTestOut;
        public string TracePath;
        public string DiagnosticFile = "Client.p4-session.log";
        public string Fps;
        public string RefreshLock;
        public string RendererMode = "keep";
        public string AffinityPolicy = "auto";
        public ulong CustomAffinityMask;
        public int MemGuardMiB = 3481; // 3.40 GiB = 3481.6 MiB

        public static string NormalizeProfileName(string raw)
        {
            if (string.IsNullOrEmpty(raw)) return Existing;
            string s = raw.Trim().Replace('\\', '/').ToLowerInvariant();
            if (s.StartsWith("p5/", StringComparison.Ordinal))
            {
                string sub = s.Substring(3);
                if (Array.IndexOf(P5Names, sub) >= 0) return "p5/" + sub;
            }
            if (s.StartsWith("console/", StringComparison.Ordinal))
            {
                string sub = s.Substring(8);
                if (Array.IndexOf(ConsoleNames, sub) >= 0) return "console/" + sub;
            }
            if (Array.IndexOf(P5Names, s) >= 0) return "p5/" + s;
            if (Array.IndexOf(ConsoleNames, s) >= 0) return "console/" + s;
            return s;
        }

        public static bool IsNamedProfile(string value)
        {
            if (string.IsNullOrEmpty(value)) return false;
            if (Array.IndexOf(P4Names, value) >= 0) return true;
            if (value.StartsWith("p5/", StringComparison.Ordinal))
            {
                return Array.IndexOf(P5Names, value.Substring(3)) >= 0;
            }
            if (value.StartsWith("console/", StringComparison.Ordinal))
            {
                return Array.IndexOf(ConsoleNames, value.Substring(8)) >= 0;
            }
            return Array.IndexOf(P5Names, value) >= 0 || Array.IndexOf(ConsoleNames, value) >= 0;
        }

        public static LaunchOptions Parse(string[] args, string root)
        {
            LaunchOptions options = new LaunchOptions();
            string pref = Path.Combine(root, "launcher-profile.txt");
            if (File.Exists(pref) && new FileInfo(pref).Length < 120)
            {
                string saved = NormalizeProfileName(File.ReadAllText(pref).Trim());
                if (saved == Existing || saved == Auto || IsNamedProfile(saved))
                    options.Profile = saved;
            }

            string rendererPref = Path.Combine(root, "launcher-renderer.txt");
            if (File.Exists(rendererPref) && new FileInfo(rendererPref).Length < 40)
            {
                string rVal = File.ReadAllText(rendererPref).Trim().ToLowerInvariant();
                if (rVal == "native" || rVal == "dxvk") options.RendererMode = rVal;
            }

            for (int i = 0; i < args.Length; i++)
            {
                switch (args[i].ToLowerInvariant())
                {
                    case "--self-test": options.SelfTest = true; break;
                    case "--hw-detect": options.HwDetectOnly = true; break;
                    case "--rollback-dxvk": options.RollbackDxvkOnly = true; break;
                    case "--repair-option": options.RepairOnly = true; break;
                    case "--fast-overlay": options.UseFastOverlay = true; break;
                    case "--diagnostic": options.Diagnostic = true; break;
                    case "--diagnostic-log":
                        options.DiagnosticFile = Next(args, ref i);
                        options.Diagnostic = true;
                        break;
                    case "--profile":
                        options.Profile = NormalizeProfileName(Next(args, ref i));
                        break;
                    case "--self-test-out": options.SelfTestOut = Next(args, ref i); break;
                    case "--perf-trace": options.TracePath = Next(args, ref i); break;
                    case "--foreground-fps": options.Fps = Next(args, ref i); break;
                    case "--refresh-lock": options.RefreshLock = Next(args, ref i); break;
                    case "--renderer":
                        options.RendererMode = Next(args, ref i).ToLowerInvariant();
                        break;
                    case "--pcore-affinity":
                        options.AffinityPolicy = "pcore";
                        break;
                    case "--no-pcore-affinity":
                        options.AffinityPolicy = "off";
                        break;
                    case "--affinity-mask":
                        string hex = Next(args, ref i).Trim();
                        if (hex.StartsWith("0x", StringComparison.OrdinalIgnoreCase)) hex = hex.Substring(2);
                        ulong parsedMask;
                        if (!ulong.TryParse(hex, NumberStyles.HexNumber, CultureInfo.InvariantCulture, out parsedMask) || parsedMask == 0UL)
                            throw new ArgumentException("亲和性掩码必须是有效的非零十六进制数（如 0x0000FFFF）。");
                        options.AffinityPolicy = "custom";
                        options.CustomAffinityMask = parsedMask & 0xFFFFFFFFUL;
                        break;
                    case "--mem-guard":
                    case "--mem-guard-mib":
                        int mib;
                        if (!int.TryParse(Next(args, ref i), NumberStyles.None, CultureInfo.InvariantCulture, out mib) ||
                            mib < 2048 || mib > 3900)
                            throw new ArgumentException("32 位内存水位阈值仅允许 2048..3900 MiB（默认 3481 MiB = 3.4 GiB）。");
                        options.MemGuardMiB = mib;
                        break;
                    default:
                        throw new ArgumentException("不支持的启动参数：" + args[i]);
                }
            }

            if (!Regex.IsMatch(options.DiagnosticFile, @"^Client\.p[45]-[a-z0-9-]{1,50}\.log$", RegexOptions.CultureInvariant))
                throw new ArgumentException("诊断文件名不符合本地命名规则。");
            if (options.Profile != Existing && options.Profile != Baseline && options.Profile != Auto && !IsNamedProfile(options.Profile))
                throw new ArgumentException("未知画质/高刷档位：" + options.Profile);
            if (options.Fps != null &&
                options.Fps != "60" && options.Fps != "90" && options.Fps != "100" && options.Fps != "120" &&
                options.Fps != "144" && options.Fps != "165" && options.Fps != "240")
                throw new ArgumentException("帧率仅允许 60 / 90 / 100 / 120 / 144 / 165 / 240。");
            if (options.RefreshLock != null && options.RefreshLock != "0" && options.RefreshLock != "1")
                throw new ArgumentException("同步开关仅允许 0 或 1。");
            if (options.RendererMode != "keep" && options.RendererMode != "native" && options.RendererMode != "dxvk")
                throw new ArgumentException("渲染后端仅允许 native 或 dxvk。");
            if (options.Profile == Baseline && (options.UseFastOverlay || options.Fps != null || options.RefreshLock != null || options.RendererMode == "dxvk"))
                throw new ArgumentException("基线不能同时启用优化覆盖层、DXVK 或帧率改写。");
            return options;
        }

        private static string Next(string[] args, ref int index)
        {
            if (index + 1 >= args.Length || args[index + 1].StartsWith("--", StringComparison.Ordinal))
                throw new ArgumentException("启动参数缺少值。");
            return args[++index];
        }

        public static void SaveChoice(string root, string profile)
        {
            string norm = NormalizeProfileName(profile);
            if (norm != Existing && norm != Auto && !IsNamedProfile(norm)) return;
            WriteAtomicChoice(Path.Combine(root, "launcher-profile.txt"), norm);
        }

        public static void SaveRendererChoice(string root, string renderer)
        {
            if (renderer != "native" && renderer != "dxvk") return;
            WriteAtomicChoice(Path.Combine(root, "launcher-renderer.txt"), renderer);
        }

        private static void WriteAtomicChoice(string target, string content)
        {
            string temp = target + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                File.WriteAllText(temp, content + "\r\n", new UTF8Encoding(false));
                if (File.Exists(target)) File.Replace(temp, target, null);
                else File.Move(temp, target);
            }
            finally { if (File.Exists(temp)) File.Delete(temp); }
        }
    }

    internal sealed class LaunchTrace : IDisposable
    {
        private readonly Stopwatch clock = Stopwatch.StartNew();
        private readonly StreamWriter writer;
        public LaunchTrace(string path)
        {
            if (path != null)
                writer = new StreamWriter(new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.Read), Encoding.ASCII);
        }
        public long Milliseconds { get { return clock.ElapsedMilliseconds; } }
        public void Mark(string stage, long data)
        {
            if (writer == null) return;
            // The public schema permits only internal stage IDs and integers, not paths or log content.
            writer.WriteLine("{0},{1},{2}", Milliseconds, stage, data);
            writer.Flush();
        }
        public void Mark(string stage) { Mark(stage, 0); }
        public void Status(SplashForm form, string text)
        {
            if (form != null && !form.IsDisposed)
                form.SetStatus(string.Format("{0}（{1:F1} 秒）", text, Milliseconds / 1000.0));
        }
        public void Dispose() { if (writer != null) writer.Dispose(); }
    }

    internal sealed class ProfileSettings
    {
        private const int MiB = 1024 * 1024;
        private const string FastDirectory = "fast_overlay_p4";
        private static readonly HashSet<string> SupportedFastPaths = new HashSet<string>(StringComparer.Ordinal)
        {
            "PerformanceStateReferenceTable.xml", "DefaultHigh.xml", "DefaultMedium.xml", "DefaultLow.xml",
            "Database/FontConfig.txt", "Database/FontConfig_zh-Hans.txt", "Database/GlobalPreloading.xml",
            "Database/MapRenderTimeInfo.xml"
        };

        public XmlElement System;
        public XmlElement Option;
        public int WarmupMiB = 64;
        public int ConfiguredForegroundFps;

        public static string ResolveProfileXmlPath(string root, string normalizedProfile)
        {
            if (normalizedProfile.StartsWith("p5/", StringComparison.Ordinal))
            {
                return Path.Combine(Path.Combine(Path.Combine(root, "profiles"), "p5"), normalizedProfile.Substring(3) + ".xml");
            }
            if (normalizedProfile.StartsWith("console/", StringComparison.Ordinal))
            {
                return Path.Combine(Path.Combine(Path.Combine(root, "profiles"), "console"), normalizedProfile.Substring(8) + ".xml");
            }
            return Path.Combine(Path.Combine(root, "profiles"), normalizedProfile + ".xml");
        }

        public static string ExpectedXmlNameAttr(string normalizedProfile)
        {
            if (normalizedProfile.StartsWith("p5/", StringComparison.Ordinal))
            {
                return normalizedProfile.Substring(3);
            }
            if (normalizedProfile.StartsWith("console/", StringComparison.Ordinal))
            {
                return normalizedProfile.Substring(8);
            }
            return normalizedProfile;
        }

        public static ProfileSettings Read(string root, LaunchOptions options, string effectiveProfile)
        {
            ProfileSettings result = new ProfileSettings();
            if (effectiveProfile == LaunchOptions.Baseline) result.WarmupMiB = 0;
            if (LaunchOptions.IsNamedProfile(effectiveProfile))
            {
                string file = ResolveProfileXmlPath(root, effectiveProfile);
                string expectedAttr = ExpectedXmlNameAttr(effectiveProfile);
                XmlElement spec = ReadXml(file, 65536).DocumentElement;
                if (spec == null || spec.Name != "KritikaProfile" || spec.GetAttribute("name") != expectedAttr)
                    throw new FormatException("配置档与名称不匹配：" + effectiveProfile);
                result.System = RequiredChild(spec, "System");
                result.Option = RequiredChild(spec, "Option");
                if (!int.TryParse(spec.GetAttribute("warmupMiB"), out result.WarmupMiB) ||
                    result.WarmupMiB < 0 || result.WarmupMiB > 128)
                    throw new FormatException("配置档预热预算超界。");
                ValidateSystem(result.System);
                result.ConfiguredForegroundFps = ValidateOption(result.Option);
            }
            if (options.Fps != null)
            {
                int cliFps;
                if (int.TryParse(options.Fps, NumberStyles.None, CultureInfo.InvariantCulture, out cliFps))
                    result.ConfiguredForegroundFps = cliFps;
            }
            if (options.UseFastOverlay) VerifyFastOverlay(root);
            return result;
        }

        private static XmlElement RequiredChild(XmlElement e, string name)
        {
            XmlNodeList nodes = e.SelectNodes(name);
            if (nodes.Count != 1) throw new FormatException("预设节点缺失或有重复：" + name);
            return (XmlElement)nodes[0];
        }

        public static XmlDocument ReadXml(string path, long limit)
        {
            if (new FileInfo(path).Length > limit) throw new FormatException("XML 大小超限。");
            XmlReaderSettings settings = new XmlReaderSettings();
            settings.DtdProcessing = DtdProcessing.Prohibit;
            settings.XmlResolver = null;
            settings.MaxCharactersInDocument = limit;
            XmlDocument doc = new XmlDocument();
            doc.PreserveWhitespace = true;
            doc.XmlResolver = null;
            using (XmlReader reader = XmlReader.Create(path, settings)) doc.Load(reader);
            return doc;
        }

        private static bool OneOf(string input, params string[] values)
        {
            return Array.IndexOf(values, input) >= 0;
        }

        private static void ValidateSystem(XmlElement e)
        {
            long caches = 0;
            HashSet<string> used = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (XmlElement section in Elements(e))
                foreach (XmlElement prop in Elements(section))
                {
                    string k = section.Name + "/" + prop.Name;
                    string v = prop.GetAttribute("value");
                    if (!used.Add(k) || prop.HasChildNodes || prop.Attributes.Count != 1)
                        throw new FormatException("配置档包含重复或非叶子值。");
                    switch (k)
                    {
                        case "Cache/AnimationFormatCacheMemory":
                        case "Cache/SharedTextureCacheMemory":
                        case "Cache/SharedEffectTextureCacheMemory":
                        case "Cache/SharedMapObjectTextureCacheMemory":
                            int n;
                            if (!int.TryParse(v, NumberStyles.None, CultureInfo.InvariantCulture, out n) ||
                                n < 16 * MiB || n > 128 * MiB || n % MiB != 0)
                                throw new FormatException("单项缓存超界。");
                            caches += n;
                            break;
                        case "Graphics/BackgroundLoadMipmap":
                        case "preload/usemappreload":
                        case "Physx/loadstaticobject":
                            if (!OneOf(v, "true")) throw new FormatException("布尔值不符合配置档规范。");
                            break;
                        case "dev/emptyworkingset":
                        case "Physx/enablevisualization":
                            if (!OneOf(v, "false")) throw new FormatException("布尔值不符合配置档规范。");
                            break;
                        case "Gamepad/enable":
                            if (!OneOf(v, "true", "false")) throw new FormatException("布尔值不符合配置档规范。");
                            break;
                        case "camera/fov":
                            int fov;
                            if (!int.TryParse(v, NumberStyles.None, CultureInfo.InvariantCulture, out fov) ||
                                fov < 35 || fov > 75)
                                throw new FormatException(k);
                            break;
                        case "Physx/timestepinverse": if (!OneOf(v, "60", "120")) throw new FormatException(k); break;
                        case "Physx/interation": if (!OneOf(v, "8", "10")) throw new FormatException(k); break;
                        case "Physx/gpuHeapSize": if (!OneOf(v, "32")) throw new FormatException(k); break;
                        case "Physx/hwPageMax": if (!OneOf(v, "256")) throw new FormatException(k); break;
                        case "Physx/hwConvexMax": if (!OneOf(v, "2048")) throw new FormatException(k); break;
                        default: throw new FormatException("预设包含未批准的系统节点：" + k);
                    }
                }
            if (caches > 256 * MiB) throw new FormatException("缓存总预算超过 256 MiB。");
        }

        private static IEnumerable<XmlElement> Elements(XmlElement node)
        {
            foreach (XmlNode child in node.ChildNodes)
            {
                XmlElement e = child as XmlElement;
                if (e != null) yield return e;
            }
        }

        private static int ValidateOption(XmlElement e)
        {
            int fgFps = 0;
            HashSet<string> seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (XmlElement child in Elements(e))
            {
                string type = child.GetAttribute("type");
                string val = child.GetAttribute("value");
                string expected = "uint32";
                int min = 0, max = 1, value;
                if (!seen.Add(child.Name) || child.HasChildNodes || child.Attributes.Count != 2)
                    throw new FormatException("重复或无效的 Option 值。");
                if (child.Name == "EnableOffScreenEffect")
                {
                    if (type != "bool" || (val != "false" && val != "true"))
                        throw new FormatException("Option 布尔节点非法：" + child.Name);
                    continue;
                }
                if (child.Name == "Resolution")
                {
                    Match rm = Regex.Match(val, @"^\(\s*(\d+)\s*,\s*(\d+)\s*\)$", RegexOptions.CultureInvariant);
                    int rw, rh;
                    if (type != "int2" || !rm.Success ||
                        !int.TryParse(rm.Groups[1].Value, NumberStyles.None, CultureInfo.InvariantCulture, out rw) ||
                        !int.TryParse(rm.Groups[2].Value, NumberStyles.None, CultureInfo.InvariantCulture, out rh) ||
                        rw < 640 || rw > 7680 || rh < 480 || rh > 4320)
                        throw new FormatException("Option 分辨率节点非法：" + child.Name);
                    continue;
                }
                switch (child.Name)
                {
                    // JFZR.exe native float clamp proven at VA 0x00D882FD / 0x00D8B910 is [10.0f, 500.0f]; P5 caps approved profiles at 240Hz
                    case "ForegroundMaxFrameRate": min = 20; max = 240; expected = "float"; break;
                    case "BackgroundMaxFrameRate": min = 10; max = 120; expected = "float"; break;
                    case "RenderingDistance": min = 100; max = 1000; expected = "float"; break;
                    case "StarFilterQuality": case "BloomQuality": max = 3; expected = "int32"; break;
                    case "LightMapQuality": max = 3; break;
                    case "ObjectQuantity": case "EffectPerformance": case "TextureSize": case "ScreenMode": max = 2; break;
                    case "FXAAEnable":
                    case "ShadowRendering":
                    case "BlurEffect":
                    case "RefreshRateLock":
                    case "BackGlowEffect":
                    case "DofEffect":
                    case "DynamicLight":
                    case "BillboardRendering":
                    case "ClimateEffect":
                        break;
                    default: throw new FormatException("未批准的 Option 节点：" + child.Name);
                }
                if (type != expected || !int.TryParse(val, NumberStyles.None, CultureInfo.InvariantCulture, out value)
                    || value < min || value > max)
                    throw new FormatException("Option 类型或取值超界：" + child.Name);
                if (child.Name == "ForegroundMaxFrameRate") fgFps = value;
            }
            return fgFps;
        }

        public static XmlElement Child(XmlElement parent, string name, bool create)
        {
            XmlElement found = null;
            foreach (XmlElement e in Elements(parent))
            {
                if (!string.Equals(e.Name, name, StringComparison.OrdinalIgnoreCase)) continue;
                if (found != null) throw new FormatException("原文件有重名节点：" + name);
                found = e;
            }
            if (found == null && create)
            {
                found = parent.OwnerDocument.CreateElement(name);
                parent.AppendChild(found);
            }
            return found;
        }

        public static bool SetOption(XmlElement parent, string name, string kind, string val)
        {
            XmlElement child = Child(parent, name, true);
            if (child.GetAttribute("type") == kind && child.GetAttribute("value") == val) return false;
            child.SetAttribute("type", kind);
            child.SetAttribute("value", val);
            return true;
        }

        public bool ApplyOption(XmlElement target, LaunchOptions flags)
        {
            bool changed = false;
            if (Option != null)
                foreach (XmlElement o in Elements(Option))
                    changed |= SetOption(target, o.Name, o.GetAttribute("type"), o.GetAttribute("value"));
            if (flags.Fps != null) changed |= SetOption(target, "ForegroundMaxFrameRate", "float", flags.Fps);
            if (flags.RefreshLock != null) changed |= SetOption(target, "RefreshRateLock", "uint32", flags.RefreshLock);
            return changed;
        }

        public string CreateSessionConfig(string source, string root, LaunchOptions flags, string effectiveProfile)
        {
            if (System == null && effectiveProfile != LaunchOptions.Baseline && !flags.UseFastOverlay && !flags.Diagnostic)
                return null;
            XmlDocument doc = ReadXml(source, 4 * MiB);
            XmlElement cfg = doc.DocumentElement;
            if (cfg == null || cfg.Name != "config") throw new FormatException("原有 systemconfig.xml 不是有效 config。");
            if (System != null)
                foreach (XmlElement section in Elements(System))
                {
                    XmlElement to = Child(cfg, section.Name, true);
                    foreach (XmlElement val in Elements(section))
                        Child(to, val.Name, true).SetAttribute("value", val.GetAttribute("value"));
                }
            XmlElement resource = Child(cfg, "resource", false);
            if (resource != null && (effectiveProfile == LaunchOptions.Baseline || flags.UseFastOverlay))
            {
                XmlElement previous = Child(resource, "path_6", false);
                if (previous != null)
                {
                    string value = previous.GetAttribute("value");
                    if (!OneOf(value, "", "fast_overlay", FastDirectory))
                        throw new FormatException("path_6 已被自定义挂载占用；不会覆盖用户原有资源。");
                    resource.RemoveChild(previous);
                }
                if (flags.UseFastOverlay) Child(resource, "path_6", true).SetAttribute("value", FastDirectory);
            }
            else if (flags.UseFastOverlay) throw new FormatException("原配置没有资源挂载区。");
            if (flags.Diagnostic)
            {
                XmlElement logging = Child(cfg, "logging", true);
                Child(logging, "enable", true).SetAttribute("value", "true");
                Child(logging, "debuglogenable", true).SetAttribute("value", "true");
                Child(logging, "debuglogfilebasename_client", true).SetAttribute("value", flags.DiagnosticFile);
                // Never turn on packet or UI tracing that could include sensitive data.
            }
            string path = Path.Combine(root, ".p5-session-" + Guid.NewGuid().ToString("N") + ".xml");
            try
            {
                using (FileStream stream = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                    doc.Save(stream);
                return path;
            }
            catch { if (File.Exists(path)) File.Delete(path); throw; }
        }

        private static void VerifyFastOverlay(string root)
        {
            string folder = Path.Combine(root, FastDirectory);
            if (Directory.Exists(folder) && (File.GetAttributes(folder) & FileAttributes.ReparsePoint) != 0)
                throw new IOException("优化覆盖层不能是重解析点。");
            string list = Path.Combine(folder, "fast_overlay.files.sha256");
            if (!File.Exists(list) || new FileInfo(list).Length > 16384 ||
                (File.GetAttributes(list) & FileAttributes.ReparsePoint) != 0)
                throw new IOException("优化覆盖层未生成或清单无效。");
            HashSet<string> seen = new HashSet<string>(StringComparer.Ordinal);
            foreach (string line in File.ReadAllLines(list, Encoding.ASCII))
            {
                Match m = Regex.Match(line, "^([0-9a-f]{64})  (.+)$", RegexOptions.CultureInvariant);
                if (!m.Success || !SupportedFastPaths.Contains(m.Groups[2].Value) || !seen.Add(m.Groups[2].Value))
                    throw new FormatException("优化覆盖层清单有重复或非授权路径。");
                string p = folder;
                foreach (string part in m.Groups[2].Value.Split('/'))
                {
                    p = Path.Combine(p, part);
                    if ((File.GetAttributes(p) & FileAttributes.ReparsePoint) != 0)
                        throw new IOException("禁止链接型覆盖文件。");
                }
                if (new FileInfo(p).Length > 96L * MiB)
                    throw new IOException("优化覆盖文件超过大小限制。");
                using (SHA256 hash = SHA256.Create())
                using (FileStream stream = File.OpenRead(p))
                {
                    string got = BitConverter.ToString(hash.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
                    if (got != m.Groups[1].Value) throw new IOException("优化覆盖文件未通过哈希校验。");
                }
            }
            if (!seen.Contains("PerformanceStateReferenceTable.xml") || !seen.Contains("DefaultHigh.xml")
                || !seen.Contains("DefaultMedium.xml") || !seen.Contains("DefaultLow.xml")
                || seen.Contains("Database/FontConfig.txt") != seen.Contains("Database/FontConfig_zh-Hans.txt"))
                throw new FormatException("优化覆盖层缺少配对资源或预设。");
            foreach (string entry in Directory.GetFileSystemEntries(folder))
            {
                string name = Path.GetFileName(entry);
                if ((File.GetAttributes(entry) & FileAttributes.ReparsePoint) != 0)
                    throw new IOException("拒绝链接型覆盖层条目。");
                if (Directory.Exists(entry))
                {
                    if (name != "Database") throw new IOException("覆盖层存在未声明的目录。");
                    foreach (string child in Directory.GetFileSystemEntries(entry))
                        if (Directory.Exists(child) || !seen.Contains("Database/" + Path.GetFileName(child))
                            || (File.GetAttributes(child) & FileAttributes.ReparsePoint) != 0)
                            throw new IOException("覆盖层存在未声明的条目。");
                }
                else if (name != "fast_overlay.files.sha256" && name != "fast_overlay.manifest.json" && !seen.Contains(name))
                    throw new IOException("覆盖层存在未声明的文件。");
            }
        }
    }

    internal sealed class FileCacheWarmer : IDisposable
    {
        private readonly Queue<Work> jobs = new Queue<Work>();
        private readonly Thread[] threads;
        private readonly Stopwatch clock = Stopwatch.StartNew();
        private volatile bool stopped;
        private long readBytes;
        private int completeFiles;

        private sealed class Work
        {
            public string Path;
            public long Bytes;
        }

        public FileCacheWarmer(string baseDir, bool fast, int budgetMiB)
        {
            string resource = Path.GetFullPath(Path.Combine(baseDir, "..", "Resource"));
            string root = Path.GetPathRoot(resource);
            if (budgetMiB <= 0 || string.IsNullOrEmpty(root) || root.StartsWith(@"\\", StringComparison.Ordinal)
                || new DriveInfo(root).DriveType == DriveType.Network)
            {
                threads = new Thread[0];
                return;
            }
            string overlay = Path.Combine(baseDir, fast ? "fast_overlay_p4" : "fast_overlay");
            string database = Path.Combine(resource, "Common", "Database");
            string apple = Path.Combine(resource, "AppleMain");
            string[] keys = {
                Pick(Path.Combine(overlay, "PerformanceStateReferenceTable.xml"), Path.Combine(apple, "PerformanceStateReferenceTable.xml")),
                Path.Combine(database, "ActionList.xml"),
                Path.Combine(database, "ItemList.xml"),
                Pick(Path.Combine(overlay, "Database", "FontConfig_zh-Hans.txt"), Path.Combine(database, "FontConfig_zh-Hans.txt")),
                Pick(Path.Combine(apple, "UI2", "main.swf"), Path.Combine(apple, "main.swf"), Path.Combine(baseDir, "main.swf")),
                Pick(Path.Combine(overlay, "Database", "FontConfig.txt"), Path.Combine(database, "FontConfig.txt")),
                Path.Combine(database, "DBList.xml")
            };
            long budget = Math.Min(budgetMiB, 128) * 1024L * 1024L;
            HashSet<string> seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (string path in keys)
            {
                if (budget <= 0 || path == null || !seen.Add(path)) continue;
                try
                {
                    FileInfo info = new FileInfo(path);
                    if (!info.Exists || (info.Attributes & FileAttributes.ReparsePoint) != 0) continue;
                    long n = Math.Min(budget, Math.Min(info.Length, 40L * 1024 * 1024));
                    if (n > 0) { jobs.Enqueue(new Work { Path = path, Bytes = n }); budget -= n; }
                }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
            }
            threads = new Thread[Math.Min(2, jobs.Count)];
            for (int i = 0; i < threads.Length; i++)
            {
                threads[i] = new Thread(Run);
                threads[i].IsBackground = true;
                threads[i].Priority = ThreadPriority.BelowNormal;
                threads[i].Start();
            }
        }

        private static string Pick(params string[] paths)
        {
            foreach (string p in paths) if (File.Exists(p)) return p;
            return null;
        }

        private void Run()
        {
            byte[] buffer = new byte[128 * 1024];
            while (!stopped && clock.ElapsedMilliseconds < 6000)
            {
                Work work;
                lock (jobs) { if (jobs.Count == 0) return; work = jobs.Dequeue(); }
                try
                {
                    using (FileStream f = new FileStream(work.Path, FileMode.Open, FileAccess.Read,
                        FileShare.ReadWrite | FileShare.Delete, buffer.Length, FileOptions.SequentialScan))
                    {
                        long left = work.Bytes;
                        while (left > 0 && !stopped && clock.ElapsedMilliseconds < 6000)
                        {
                            int n = f.Read(buffer, 0, (int)Math.Min(buffer.Length, left));
                            if (n == 0) break;
                            left -= n;
                            Interlocked.Add(ref readBytes, n);
                        }
                        if (left == 0) Interlocked.Increment(ref completeFiles);
                    }
                }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
            }
        }

        public void Stop(LaunchTrace trace)
        {
            stopped = true;
            trace.Mark("warmup_bytes", Interlocked.Read(ref readBytes));
            trace.Mark("warmup_completed_files", Interlocked.CompareExchange(ref completeFiles, 0, 0));
        }

        public void Dispose()
        {
            stopped = true;
            foreach (Thread t in threads) t.Join(100);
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
            try
            {
                LaunchOptions flags = LaunchOptions.Parse(args, baseDir);
                if (flags.SelfTest) return RunSelfTest(baseDir, flags.SelfTestOut, flags.MemGuardMiB);
                if (flags.HwDetectOnly) return RunHwDetect(flags.SelfTestOut);
                if (flags.RollbackDxvkOnly)
                {
                    using (Process active = FindRunningGame(Path.Combine(baseDir, "JFZR.exe")))
                        if (active != null) throw new IOException("请先关闭当前本地客户端再回滚 DXVK。");
                    DxvkManager.RollbackToNative(baseDir);
                    LaunchOptions.SaveRendererChoice(baseDir, "native");
                    return 0;
                }
                using (LaunchTrace trace = new LaunchTrace(flags.TracePath))
                    return Launch(baseDir, flags, trace);
            }
            catch (Exception ex)
            {
                ShowError("启动器设置或参数无效：\r\n" + ex.Message);
                return 9;
            }
        }

        private static ulong ResolveTargetAffinityMask(LaunchOptions flags, HardwareSnapshot hw)
        {
            if (flags.AffinityPolicy == "off") return 0UL;
            if (flags.AffinityPolicy == "custom")
            {
                ulong masked = flags.CustomAffinityMask & hw.SystemAffinityMask;
                return masked != 0UL ? masked : flags.CustomAffinityMask;
            }
            if (flags.AffinityPolicy == "pcore")
            {
                return hw.PCoreAffinityMask;
            }
            // "auto": bind strictly to P-Cores when Intel 12-14th Gen hybrid CPU (P+E) is detected
            if (hw.IsHybridCpu && hw.PCoreAffinityMask != 0UL)
            {
                return hw.PCoreAffinityMask;
            }
            return 0UL;
        }

        private static void TryApplyProcessAffinity(Process proc, ulong mask)
        {
            if (proc == null || mask == 0UL) return;
            try
            {
                if (proc.HasExited) return;
                uint m32 = (uint)(mask & 0xFFFFFFFFUL);
                if (m32 == 0U) return;
                if (IntPtr.Size == 4)
                {
                    proc.ProcessorAffinity = new IntPtr(unchecked((int)m32));
                }
                else
                {
                    proc.ProcessorAffinity = new IntPtr((long)m32);
                }
            }
            catch { }
        }

        private static string ResolveAutoProfile(string baseDir, HardwareSnapshot hw)
        {
            string recommended = hw.RecommendedP5Profile;
            if (!string.IsNullOrEmpty(recommended) &&
                File.Exists(ProfileSettings.ResolveProfileXmlPath(baseDir, recommended)))
            {
                return recommended;
            }
            if (File.Exists(ProfileSettings.ResolveProfileXmlPath(baseDir, "balanced-144hz")))
            {
                return "balanced-144hz";
            }
            return LaunchOptions.Existing;
        }

        private static bool IsHighDpiAwareConfigured(string gameExePath)
        {
            if (string.IsNullOrEmpty(gameExePath)) return false;
            try
            {
                string fullExe = Path.GetFullPath(gameExePath);
                using (RegistryKey key = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers", false))
                {
                    if (key == null) return false;
                    object valObj = key.GetValue(fullExe);
                    if (valObj == null)
                    {
                        string[] names = key.GetValueNames();
                        for (int i = 0; i < names.Length; i++)
                        {
                            if (string.Equals(names[i], fullExe, StringComparison.OrdinalIgnoreCase))
                            {
                                valObj = key.GetValue(names[i]);
                                break;
                            }
                        }
                    }
                    if (valObj == null) return false;
                    string raw = valObj.ToString();
                    return Regex.IsMatch(raw, @"(?:^|\s)~?HIGHDPIAWARE(?:\s|$)", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
                }
            }
            catch
            {
                return false;
            }
        }

        private static int Launch(string baseDir, LaunchOptions flags, LaunchTrace trace)
        {
            trace.Mark("launcher_start");
            int refreshHz = DesktopRefreshRate();
            HardwareSnapshot hw = HardwareTopologyProbe.Probe(refreshHz);
            string effectiveProfile = flags.Profile == LaunchOptions.Auto ? ResolveAutoProfile(baseDir, hw) : flags.Profile;
            ProfileSettings profile = ProfileSettings.Read(baseDir, flags, effectiveProfile);
            string gameExe = Path.Combine(baseDir, "JFZR.exe");
            if (flags.RepairOnly)
            {
                using (Process active = FindRunningGame(gameExe))
                    if (active != null) throw new IOException("请先关闭当前本地客户端。");
                EnsureSafeOptionXml(Path.Combine(baseDir, "option.xml"), gameExe, profile, flags);
                return 0;
            }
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

            Process existingGame = FindRunningGame(gameExe);
            if (existingGame != null)
            {
                using (existingGame) FocusProcessWindow(existingGame);
                trace.Mark("existing_client");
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
                FileCacheWarmer warmer = null;
                NotifyIcon tray = null;
                string sessionConfig = null;
                Process gameProc = null;

                try
                {
                    splash = new SplashForm(splashPng, iconIco);
                    trace.Status(splash, "正在检测本地服务端与硬件拓扑");
                    splash.Show();
                    Application.DoEvents();
                    trace.Mark("server_probe");
                    try { warmer = new FileCacheWarmer(baseDir, flags.UseFastOverlay, profile.WarmupMiB); }
                    catch (IOException) { trace.Mark("warmup_unavailable"); }
                    catch (UnauthorizedAccessException) { trace.Mark("warmup_unavailable"); }

                    if (!IsServerReady())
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

                        if (!serverProc.Start()) throw new IOException("无法启动本地服务端。");
                        startedServerByMe = true;
                        serverProc.BeginOutputReadLine();
                        serverProc.BeginErrorReadLine();

                        DateTime deadline = DateTime.UtcNow.AddSeconds(90);
                        bool ready = false;
                        int lastTick = -1;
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
                            ShowError("本地服务端在 90 秒内未完成端口 3331/3332/3333 就绪。\r\n请查看日志：" + Path.Combine(logDir, "server.log"));
                            return 4;
                        }
                    }

                    trace.Mark("server_ports_ready");
                    bool highDpiAware = IsHighDpiAwareConfigured(gameExe);
                    if (effectiveProfile == LaunchOptions.Baseline && DxvkManager.IsDxvkActive(baseDir))
                    {
                        DxvkManager.RollbackToNative(baseDir);
                    }
                    else if (flags.RendererMode != "keep")
                    {
                        DxvkManager.ApplyMode(baseDir, flags.RendererMode, profile.ConfiguredForegroundFps, highDpiAware);
                    }
                    else if (DxvkManager.IsDxvkActive(baseDir))
                    {
                        DxvkManager.RefreshActiveConfig(baseDir, profile.ConfiguredForegroundFps, highDpiAware);
                    }

                    sessionConfig = profile.CreateSessionConfig(configXml, baseDir, flags, effectiveProfile);
                    EnsureSafeOptionXml(optionXml, gameExe, profile, flags);
                    trace.Mark("display_option_prepared");
                    trace.Mark("desktop_refresh_hz", refreshHz);
                    trace.Status(splash, "服务端已就绪，正在启动客户端");
                    Application.DoEvents();

                    ProcessStartInfo gamePsi = new ProcessStartInfo();
                    gamePsi.FileName = gameExe;
                    gamePsi.Arguments = "--config " + (sessionConfig == null ? "systemconfig.xml" : Path.GetFileName(sessionConfig));
                    gamePsi.WorkingDirectory = baseDir;
                    gamePsi.UseShellExecute = false;
                    trace.Mark("client_launch_requested");
                    gameProc = Process.Start(gamePsi);
                    if (gameProc == null)
                    {
                        ShowError("无法拉起游戏主程序 JFZR.exe。");
                        return 5;
                    }
                    trace.Mark("client_started", gameProc.Id);

                    ulong affinityMask = ResolveTargetAffinityMask(flags, hw);
                    if (affinityMask != 0UL)
                    {
                        TryApplyProcessAffinity(gameProc, affinityMask);
                    }

                    long hideDeadline = trace.Milliseconds + 120000;
                    int lastShown = -1;
                    bool shown = false;
                    while (trace.Milliseconds < hideDeadline && !gameProc.HasExited)
                    {
                        Application.DoEvents();
                        if (VisibleClientWindow(gameProc))
                        {
                            trace.Mark("window_visible");
                            shown = true;
                            break;
                        }
                        int seconds = (int)(trace.Milliseconds / 1000);
                        if (seconds != lastShown)
                        {
                            lastShown = seconds;
                            trace.Status(splash, "正在加载《疾风之刃》客户端资源");
                        }
                        Thread.Sleep(75);
                    }
                    if (!shown && !gameProc.HasExited) trace.Mark("window_timeout");
                    if (affinityMask != 0UL)
                    {
                        TryApplyProcessAffinity(gameProc, affinityMask);
                    }
                    if (warmer != null) warmer.Stop(trace);
                    CloseSplash(splash);
                    splash = null;

                    if (!gameProc.HasExited && flags.TracePath == null)
                    {
                        try { tray = CreateTray(baseDir, hw, effectiveProfile); }
                        catch (InvalidOperationException) { }
                    }

                    MemoryWatermarkGuard memGuard = new MemoryWatermarkGuard(baseDir, flags.MemGuardMiB, effectiveProfile);
                    while (!gameProc.WaitForExit(150))
                    {
                        Application.DoEvents();
                        memGuard.Poll(gameProc, trace.Milliseconds, tray);
                    }
                    int exitCode = gameProc.ExitCode;
                    trace.Mark("client_exit", exitCode);
                    if (exitCode != 0 || !shown)
                    {
                        RecordCrashHint(baseDir, exitCode, memGuard.PeakVirtualMiB, memGuard.PeakWorkingSetMiB, memGuard.PeakPrivateMiB);
                        trace.Mark("check_local_crash_record");
                    }
                    return exitCode;
                }
                catch (Exception ex)
                {
                    CloseSplash(splash);
                    ShowError("启动《疾风之刃》时发生异常：\r\n" + ex.Message);
                    return 9;
                }
                finally
                {
                    CloseSplash(splash);
                    if (warmer != null) warmer.Dispose();
                    if (tray != null) { tray.Visible = false; tray.ContextMenu.Dispose(); tray.Dispose(); }
                    if (gameProc != null) gameProc.Dispose();
                    if (sessionConfig != null)
                    {
                        try { File.Delete(sessionConfig); } catch (IOException) { }
                        catch (UnauthorizedAccessException) { }
                    }
                    if (startedServerByMe) TryGracefulStopServer(controlJson, serverProc);
                    if (consoleOut != null) { try { consoleOut.Dispose(); } catch { } }
                    if (consoleErr != null) { try { consoleErr.Dispose(); } catch { } }
                    if (serverProc != null) { try { serverProc.Dispose(); } catch { } }
                }
            }
        }

        private static bool VisibleClientWindow(Process process)
        {
            try
            {
                process.Refresh();
                IntPtr handle = process.MainWindowHandle;
                return handle != IntPtr.Zero && NativeMethods.IsWindowVisible(handle);
            }
            catch (InvalidOperationException) { return false; }
            catch (System.ComponentModel.Win32Exception) { return false; }
        }

        private static int DesktopRefreshRate()
        {
            try
            {
                NativeMethods.DEVMODE mode = new NativeMethods.DEVMODE();
                mode.dmSize = (short)Marshal.SizeOf(typeof(NativeMethods.DEVMODE));
                return NativeMethods.EnumDisplaySettings(null, -1, ref mode) && mode.dmDisplayFrequency > 1
                    ? mode.dmDisplayFrequency : 0;
            }
            catch { return 0; }
        }

        private static NotifyIcon CreateTray(string root, HardwareSnapshot hw, string activeProfile)
        {
            NotifyIcon tray = new NotifyIcon();
            tray.Text = "疾风之刃 v5 启动器：" + activeProfile;
            tray.Icon = SystemIcons.Application;
            ContextMenu menu = new ContextMenu();

            menu.MenuItems.Add("下次启动：硬件自动推荐 (" + hw.RecommendedP5Profile + ")", delegate
            {
                SaveTrayChoice(root, LaunchOptions.Auto, tray);
            });
            menu.MenuItems.Add("下次启动：保留原设置", delegate
            {
                SaveTrayChoice(root, LaunchOptions.Existing, tray);
            });

            MenuItem p5Menu = new MenuItem("下次启动：P5 五档高刷矩阵");
            for (int i = 0; i < LaunchOptions.P5Names.Length; i++)
            {
                string p5Captured = "p5/" + LaunchOptions.P5Names[i];
                p5Menu.MenuItems.Add(p5Captured, delegate { SaveTrayChoice(root, p5Captured, tray); });
            }
            menu.MenuItems.Add(p5Menu);

            MenuItem consoleMenu = new MenuItem("下次启动：主机/掌机适配档 (Console)");
            for (int i = 0; i < LaunchOptions.ConsoleNames.Length; i++)
            {
                string consoleCaptured = "console/" + LaunchOptions.ConsoleNames[i];
                consoleMenu.MenuItems.Add(consoleCaptured, delegate { SaveTrayChoice(root, consoleCaptured, tray); });
            }
            menu.MenuItems.Add(consoleMenu);

            MenuItem p4Menu = new MenuItem("下次启动：P4 兼容档位");
            for (int i = 0; i < LaunchOptions.P4Names.Length; i++)
            {
                string p4Captured = LaunchOptions.P4Names[i];
                p4Menu.MenuItems.Add(p4Captured, delegate { SaveTrayChoice(root, p4Captured, tray); });
            }
            menu.MenuItems.Add(p4Menu);

            MenuItem rendererMenu = new MenuItem("下次启动渲染后端 (D3D9 / DXVK)");
            rendererMenu.MenuItems.Add("原生 D3D9 (无损卸载/回滚 DXVK)", delegate
            {
                SaveTrayRendererChoice(root, "native", tray);
            });
            rendererMenu.MenuItems.Add("DXVK-D3D9 (需放置 dxvk\\x32\\d3d9.dll)", delegate
            {
                SaveTrayRendererChoice(root, "dxvk", tray);
            });
            menu.MenuItems.Add(rendererMenu);

            menu.MenuItems.Add("诊断：本机日志与 3.4GiB 内存守护记录", delegate
            {
                try { Process.Start("explorer.exe", "\"" + root + "\""); } catch { }
            });

            tray.ContextMenu = menu;
            tray.Visible = true;
            return tray;
        }

        private static void SaveTrayChoice(string root, string choice, NotifyIcon tray)
        {
            try
            {
                LaunchOptions.SaveChoice(root, choice);
                tray.ShowBalloonTip(2000, "下次启动档位已保存", choice, ToolTipIcon.Info);
            }
            catch (IOException) { tray.ShowBalloonTip(2000, "未能保存档位", "请检查本地文件。", ToolTipIcon.Warning); }
            catch (UnauthorizedAccessException) { tray.ShowBalloonTip(2000, "未能保存档位", "请检查目录权限。", ToolTipIcon.Warning); }
        }

        private static void SaveTrayRendererChoice(string root, string mode, NotifyIcon tray)
        {
            try
            {
                LaunchOptions.SaveRendererChoice(root, mode);
                tray.ShowBalloonTip(2000, "下次启动渲染后端已保存", mode, ToolTipIcon.Info);
            }
            catch (IOException) { tray.ShowBalloonTip(2000, "未能保存后端", "请检查本地文件。", ToolTipIcon.Warning); }
            catch (UnauthorizedAccessException) { tray.ShowBalloonTip(2000, "未能保存后端", "请检查目录权限。", ToolTipIcon.Warning); }
        }

        private static void RecordCrashHint(string root, int code, long peakVirtMiB, long peakWsMiB, long peakPrivMiB)
        {
            try
            {
                string log = Path.Combine(root, "launcher-p4-last-crash.txt");
                // Do not move dumps (they may contain sensitive in-memory data).
                File.WriteAllText(log,
                    DateTime.UtcNow.ToString("o", CultureInfo.InvariantCulture) + " ExitCode=" + code +
                    " PeakVirtualMiB=" + peakVirtMiB + " PeakWorkingSetMiB=" + peakWsMiB + " PeakPrivateMiB=" + peakPrivMiB +
                    "\r\n检查本机 Client.p4-session.log、launcher-p5-memguard.log、客户端目录及 Windows 错误报告/LocalDumps；转储不要上传。\r\n",
                    new UTF8Encoding(false));
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }

        private static string SanitizeJsonText(string raw)
        {
            if (string.IsNullOrEmpty(raw)) return "";
            return Regex.Replace(raw, "[^a-zA-Z0-9_(), /:.-]", "");
        }

        private static int RunHwDetect(string outPath)
        {
            HardwareSnapshot hw = HardwareTopologyProbe.Probe(DesktopRefreshRate());
            string report = string.Format(
                CultureInfo.InvariantCulture,
                "{{\r\n" +
                "  \"launcher_version\": \"5.0.0.0\",\r\n" +
                "  \"cpu_name\": \"{0}\",\r\n" +
                "  \"gpu_name\": \"{1}\",\r\n" +
                "  \"p_cores\": {2},\r\n" +
                "  \"e_cores\": {3},\r\n" +
                "  \"logical_threads\": {4},\r\n" +
                "  \"hybrid_cpu\": {5},\r\n" +
                "  \"pcore_affinity_mask\": \"0x{6:X8}\",\r\n" +
                "  \"ram_mib\": {7},\r\n" +
                "  \"vram_mib\": {8},\r\n" +
                "  \"desktop_refresh_hz\": {9},\r\n" +
                "  \"recommended_p5_profile\": \"{10}\",\r\n" +
                "  \"recommended_renderer\": \"{11}\"\r\n" +
                "}}\r\n",
                SanitizeJsonText(hw.CpuName),
                SanitizeJsonText(hw.GpuName),
                hw.PCores,
                hw.ECores,
                hw.LogicalThreads,
                hw.IsHybridCpu ? "true" : "false",
                hw.PCoreAffinityMask & 0xFFFFFFFFUL,
                hw.RamMiB,
                hw.VramMiB,
                hw.RefreshHz,
                hw.RecommendedP5Profile,
                hw.RecommendedRenderer);

            if (!string.IsNullOrEmpty(outPath))
            {
                File.WriteAllText(outPath, report, Encoding.UTF8);
            }
            return 0;
        }

        private static int CountAvailableP5Profiles(string baseDir)
        {
            int count = 0;
            for (int i = 0; i < LaunchOptions.P5Names.Length; i++)
            {
                string path = ProfileSettings.ResolveProfileXmlPath(baseDir, "p5/" + LaunchOptions.P5Names[i]);
                if (File.Exists(path)) count++;
            }
            return count;
        }

        private static int CountAvailableConsoleProfiles(string baseDir)
        {
            int count = 0;
            for (int i = 0; i < LaunchOptions.ConsoleNames.Length; i++)
            {
                string path = ProfileSettings.ResolveProfileXmlPath(baseDir, "console/" + LaunchOptions.ConsoleNames[i]);
                if (File.Exists(path)) count++;
            }
            return count;
        }

        private static int RunSelfTest(string baseDir, string outPath, int memGuardMiB)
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
            bool gameRunning;
            using (Process existing = FindRunningGame(gameExe)) gameRunning = existing != null;

            HardwareSnapshot hw = HardwareTopologyProbe.Probe(DesktopRefreshRate());
            int p5Count = CountAvailableP5Profiles(baseDir);
            int consoleCount = CountAvailableConsoleProfiles(baseDir);
            bool highDpiAware = IsHighDpiAwareConfigured(gameExe);
            bool dxvkActive = DxvkManager.IsDxvkActive(baseDir);

            string report = string.Format(
                CultureInfo.InvariantCulture,
                "{{\r\n" +
                "  \"self_test\": true,\r\n" +
                "  \"launcher_version\": \"5.0.0.0\",\r\n" +
                "  \"files_ok\": {0},\r\n" +
                "  \"splash_exists\": {1},\r\n" +
                "  \"icon_exists\": {2},\r\n" +
                "  \"ports_3331_3333_ready\": {3},\r\n" +
                "  \"control_ping_ok\": {4},\r\n" +
                "  \"option_xml\": \"{5}\",\r\n" +
                "  \"game_currently_running\": {6},\r\n" +
                "  \"p5_profiles_found\": {7},\r\n" +
                "  \"console_profiles_found\": {8},\r\n" +
                "  \"high_dpi_aware\": {9},\r\n" +
                "  \"detected_p_cores\": {10},\r\n" +
                "  \"detected_e_cores\": {11},\r\n" +
                "  \"hybrid_cpu\": {12},\r\n" +
                "  \"recommended_pcore_mask\": \"0x{13:X8}\",\r\n" +
                "  \"ram_mib\": {14},\r\n" +
                "  \"vram_mib\": {15},\r\n" +
                "  \"desktop_refresh_hz\": {16},\r\n" +
                "  \"recommended_p5_profile\": \"{17}\",\r\n" +
                "  \"dxvk_active\": {18},\r\n" +
                "  \"mem_guard_limit_mib\": {19}\r\n" +
                "}}",
                filesOk ? "true" : "false",
                File.Exists(splashPng) ? "true" : "false",
                File.Exists(iconIco) ? "true" : "false",
                portsReady ? "true" : "false",
                pingOk ? "true" : "false",
                Regex.Replace(optionStatus, "[^a-zA-Z0-9_(), :.=+-]", ""),
                gameRunning ? "true" : "false",
                p5Count,
                consoleCount,
                highDpiAware ? "true" : "false",
                hw.PCores,
                hw.ECores,
                hw.IsHybridCpu ? "true" : "false",
                hw.PCoreAffinityMask & 0xFFFFFFFFUL,
                hw.RamMiB,
                hw.VramMiB,
                hw.RefreshHz,
                hw.RecommendedP5Profile,
                dxvkActive ? "true" : "false",
                memGuardMiB);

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
                using (FileStream fs = File.OpenRead(path))
                    if (fs.ReadByte() != 0xFF || fs.ReadByte() != 0xFE) return "non_utf16le_bom";
                XmlDocument doc = ProfileSettings.ReadXml(path, 32L * 1024 * 1024);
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

        private static void GetEffectiveScreenMetrics(bool highDpiAware, out int effBoundsW, out int effBoundsH, out int effWorkW, out int effWorkH)
        {
            Rectangle bounds = Screen.PrimaryScreen.Bounds;
            Rectangle work = Screen.PrimaryScreen.WorkingArea;
            if (highDpiAware)
            {
                // HIGHDPIAWARE AppCompat flag is active on JFZR.exe; validate against physical Bounds/WorkingArea
                // so S08's 4K TV and handheld native resolutions are not downgraded by desktop DPI scaling.
                effBoundsW = Math.Max(640, bounds.Width);
                effBoundsH = Math.Max(480, bounds.Height);
                effWorkW = Math.Max(640, work.Width);
                effWorkH = Math.Max(480, work.Height);
                return;
            }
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
            // JFZR.exe is DPI-unaware by default, so its windowed Resolution must be expressed in 96-DPI logical pixels
            // to avoid overflowing the monitor when Windows desktop scaling (>100%) is active.
            effBoundsW = Math.Max(640, (int)Math.Round(bounds.Width * 96.0 / dpiX));
            effBoundsH = Math.Max(480, (int)Math.Round(bounds.Height * 96.0 / dpiY));
            effWorkW = Math.Max(640, (int)Math.Round(work.Width * 96.0 / dpiX));
            effWorkH = Math.Max(480, (int)Math.Round(work.Height * 96.0 / dpiY));
        }

        private static void PickStandardSafeResolution(int logicalWorkW, int logicalWorkH, out int safeW, out int safeH)
        {
            int bestW = 0;
            int bestH = 0;
            try
            {
                NativeMethods.DEVMODE dm = new NativeMethods.DEVMODE();
                dm.dmSize = (short)Marshal.SizeOf(typeof(NativeMethods.DEVMODE));
                for (int modeIdx = 0; NativeMethods.EnumDisplaySettings(null, modeIdx, ref dm); modeIdx++)
                {
                    if (dm.dmBitsPerPel == 32 &&
                        dm.dmPelsWidth >= 640 && dm.dmPelsHeight >= 480 &&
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

            if (bestW >= 640 && bestH >= 480)
            {
                safeW = bestW;
                safeH = bestH;
                return;
            }
            throw new InvalidOperationException("找不到能显示在桌面内的 32 位 D3D9 分辨率。");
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

        private static XmlElement OptionTree(XmlDocument doc)
        {
            if (doc.DocumentElement == null || doc.DocumentElement.Name != "allm")
                throw new FormatException("option.xml 根节点不正确。");
            XmlElement options = ProfileSettings.Child(doc.DocumentElement, "Option", false);
            if (options == null) throw new FormatException("option.xml 缺少唯一 Option 节点。");
            return options;
        }

        private static void EnsureSafeOptionXml(string path, string gameExePath, ProfileSettings profile, LaunchOptions flags)
        {
            bool highDpiAware = IsHighDpiAwareConfigured(gameExePath);
            int boundW, boundH, workW, workH;
            GetEffectiveScreenMetrics(highDpiAware, out boundW, out boundH, out workW, out workH);
            XmlDocument doc = null;
            bool forceWrite = false;
            if (File.Exists(path))
            {
                try
                {
                    doc = ProfileSettings.ReadXml(path, 32L * 1024 * 1024);
                    OptionTree(doc);
                    using (FileStream f = File.OpenRead(path))
                        forceWrite = f.ReadByte() != 0xFF || f.ReadByte() != 0xFE;
                }
                catch (XmlException) { doc = null; }
                catch (FormatException) { doc = null; }
                if (doc == null)
                {
                    string backup = Path.Combine(Path.GetDirectoryName(path), "option.sm1.bak");
                    if (!File.Exists(backup)) throw new IOException("原 option.xml 损坏，没有可解析备份；原文件未改。");
                    doc = ProfileSettings.ReadXml(backup, 32L * 1024 * 1024);
                    OptionTree(doc);
                    string saved = path + ".invalid-" + Guid.NewGuid().ToString("N") + ".bak";
                    File.Copy(path, saved, false);
                    forceWrite = true;
                }
            }
            else
            {
                doc = new XmlDocument();
                doc.XmlResolver = null;
                doc.LoadXml("<allm version=\"(0,0)\"><Option type=\"Option\" version=\"(1,0)\" /></allm>");
                forceWrite = true;
            }

            XmlElement opt = OptionTree(doc);
            XmlElement res = ProfileSettings.Child(opt, "Resolution", false);
            XmlElement mode = ProfileSettings.Child(opt, "ScreenMode", false);
            bool validMode = mode != null && mode.GetAttribute("type") == "uint32" &&
                Array.IndexOf(new string[] { "0", "1", "2" }, mode.GetAttribute("value")) >= 0;
            int w, h;
            Match m = Regex.Match(res == null ? "" : res.GetAttribute("value"), @"^\(\s*(\d+)\s*,\s*(\d+)\s*\)$");
            int maxW = (highDpiAware || (validMode && mode.GetAttribute("value") != "0")) ? boundW : workW;
            int maxH = (highDpiAware || (validMode && mode.GetAttribute("value") != "0")) ? boundH : workH;
            bool validRes = res != null && res.GetAttribute("type") == "int2" && m.Success &&
                int.TryParse(m.Groups[1].Value, out w) && int.TryParse(m.Groups[2].Value, out h) &&
                w >= 640 && h >= 480 && w <= maxW && h <= maxH && IsEnumeratedDisplayMode(w, h);
            if (!validRes)
            {
                int safeW, safeH;
                PickStandardSafeResolution(highDpiAware ? boundW : workW, highDpiAware ? boundH : workH, out safeW, out safeH);
                forceWrite |= ProfileSettings.SetOption(opt, "Resolution", "int2", string.Format("({0}, {1} )", safeW, safeH));
            }
            if (!validRes || !validMode)
                forceWrite |= ProfileSettings.SetOption(opt, "ScreenMode", "uint32", "0");
            forceWrite |= profile.ApplyOption(opt, flags);
            if (forceWrite) WriteUtf16LeXml(path, doc);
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
                    using (WaitHandle wait = ar.AsyncWaitHandle)
                        if (!wait.WaitOne(250, false)) return false;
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

        private static bool SendControlVerb(string controlJsonPath, string verb, int? ownPid = null)
        {
            if (!File.Exists(controlJsonPath)) return false;
            try
            {
                string json = File.ReadAllText(controlJsonPath, Encoding.UTF8);
                Match pm = Regex.Match(json, "\"port\"\\s*:\\s*(\\d+)");
                Match tm = Regex.Match(json, "\"token\"\\s*:\\s*\"([^\"]+)\"");
                Match idm = Regex.Match(json, "\"pid\"\\s*:\\s*(\\d+)");
                if (!pm.Success || !tm.Success || !idm.Success) return false;
                int port;
                int pidNumber;
                if (!int.TryParse(pm.Groups[1].Value, out port) || port < 1 || port > 65535 ||
                    !int.TryParse(idm.Groups[1].Value, out pidNumber) || (ownPid.HasValue && ownPid.Value != pidNumber))
                    return false;
                string token = tm.Groups[1].Value;
                string pid = idm.Groups[1].Value;

                using (TcpClient tcp = new TcpClient())
                {
                    IAsyncResult ar = tcp.BeginConnect("127.0.0.1", port, null, null);
                    using (WaitHandle wait = ar.AsyncWaitHandle)
                        if (!wait.WaitOne(1500, false)) return false;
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
            if (serverProc == null) return;
            try
            {
                if (!serverProc.HasExited && SendControlVerb(controlJsonPath, "STOP", serverProc.Id))
                    serverProc.WaitForExit(15000);
            }
            catch (InvalidOperationException) { }
            // Never force-kill a database-owning server merely because it did not acknowledge STOP.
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
