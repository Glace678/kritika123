// 【模块职责】检查 PE 子系统、兼容模式和远端目标。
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

    private static string ReadPeSubsystem(string file)
    {
        try
        {
            if (!File.Exists(file))
            {
                return "missing";
            }

            using (BinaryReader reader = new BinaryReader(File.OpenRead(file)))
            {
                if (reader.BaseStream.Length < 64 || reader.ReadUInt16() != 0x5A4D)
                {
                    return "invalid";
                }

                reader.BaseStream.Position = 60;
                uint off = reader.ReadUInt32();
                if (off < 64 || off + 80 > reader.BaseStream.Length)
                {
                    return "invalid";
                }

                reader.BaseStream.Position = off;
                if (reader.ReadUInt32() != 0x00004550)
                {
                    return "invalid";
                }

                ushort machine = reader.ReadUInt16();
                reader.BaseStream.Position = off + 24 + 48;
                ushort subMaj = reader.ReadUInt16();
                ushort subMin = reader.ReadUInt16();
                string arch;
                if (machine == 0x014C)
                {
                    arch = "x86";
                }
                else
                {
                    if (machine == 0x8664)
                    {
                        arch = "x64";
                    }
                    else
                    {
                        arch = "other";
                    }
                };
                return arch + "_subsys_" + subMaj + "." + subMin;
            }
        }
        catch
        {
            return "error";
        }
    }

    private static int RunCompatReport(string root, LaunchOptions flags)
    {
        int maj, min, bld;
        NativeMethods.GetTrueWindowsVersion(out maj, out min, out bld);
        bool is64 = Environment.Is64BitOperatingSystem;
        bool localJavaOk = NativeMethods.SupportsLocalBundledJava();
        bool zgcOk = NativeMethods.SupportsZgcOnWindows();
        bool ecoServer = P9Adapter.Eco(flags.Profile);
        string selectedGc;
        if (!localJavaOk)
        {
            selectedGc = "remote_server_only";
        }
        else
        {
            if (ecoServer)
            {
                selectedGc = "SerialGC";
            }
            else
            {
                if (zgcOk)
                {
                    selectedGc = "ZGC";
                }
                else
                {
                    selectedGc = "G1GC_Win7_Win8_Safe";
                }
            }
        };
        string serBin = Path.Combine(root, @"ser\runtime\bin");
        bool ucrtBundled = File.Exists(Path.Combine(serBin, "ucrtbase.dll")) &&
                           File.Exists(Path.Combine(serBin, "vcruntime140.dll"));
        bool clientDllsBundled = File.Exists(Path.Combine(root, "d3dx9_43.dll")) &&
                                 File.Exists(Path.Combine(root, "XINPUT1_3.dll")) &&
                                 File.Exists(Path.Combine(root, "MSVCR100.dll")) &&
                                 File.Exists(Path.Combine(root, "PhysXLoader.dll"));
        string jfzrPe = ReadPeSubsystem(Path.Combine(root, "JFZR.exe"));
        string javaPe = ReadPeSubsystem(Path.Combine(serBin, "java.exe"));
        string uiFontName;
        using (Font uiFont = NativeMethods.PickUiFont(9.5f, FontStyle.Regular))
        {
            uiFontName = uiFont.Name;
        }

        uiFontName = Regex.Replace(uiFontName, "[^A-Za-z0-9 _.-]", "");

        string json =
            "{\r\n" +
            string.Format(
                CultureInfo.InvariantCulture,
                "  \"compat_report\": true,\r\n" + "  \"os_friendly\": \"{0}\",\r\n" +
                    "  \"os_major\": {1},\r\n" + "  \"os_minor\": {2},\r\n" + "  \"os_build\": {3},\r\n" +
                    "  \"os_64bit\": {4},\r\n" + "  \"clr_version\": \"{5}\",\r\n" + "  \"ram_mib\": {6},\r\n" +
                    "  \"ui_font\": \"{7}\",\r\n" + "  \"client_xp_compatible\": {8},\r\n" +
                    "  \"client_dlls_bundled\": {9},\r\n" + "  \"jfzr_pe\": \"{10}\",\r\n" +
                    "  \"local_java_supported_on_this_os\": {11},\r\n" + "  \"java_pe\": \"{12}\",\r\n" +
                    "  \"ucrt_bundled_for_win7\": {13},\r\n" + "  \"zgc_supported_on_this_os\": {14},\r\n" +
                    "  \"selected_server_gc\": \"{15}\",\r\n" +
                    "  \"win10_flip_upgrade_supported\": {16},\r\n" +
                    "  \"remote_server_configured\": \"{17}\"\r\n",
                NativeMethods.OsFriendlyName(), maj, min, bld, JsonBool(is64), Environment.Version.ToString(),
                P9Adapter.MemoryMiB(), uiFontName,
                JsonBool(jfzrPe.StartsWith("x86_subsys_5.", StringComparison.Ordinal) ||
                         jfzrPe.StartsWith("x86_subsys_4.", StringComparison.Ordinal)),
                JsonBool(clientDllsBundled), jfzrPe, JsonBool(localJavaOk), javaPe, JsonBool(ucrtBundled),
                JsonBool(zgcOk), selectedGc, JsonBool(NativeMethods.SupportsWin10FlipUpgrade()),
                string.IsNullOrEmpty(flags.RemoteServer) ? "local" : flags.RemoteServer) +
            "}\r\n";
        File.WriteAllText(flags.CompatReportOut, json, new UTF8Encoding(false));
        return 0;
    }

    private static string PromptRemoteServerHost(string currentHost, bool legacyOsNotice)
    {
        using (Form dlg = new Form())
        {
            dlg.Text = "《疾风之刃》服务器地址设置";
            dlg.FormBorderStyle = FormBorderStyle.FixedDialog;
            dlg.MaximizeBox = false;
            dlg.MinimizeBox = false;
            dlg.StartPosition = FormStartPosition.CenterScreen;
            dlg.ClientSize = new Size(460, legacyOsNotice ? 225 : 170);
            dlg.Font = NativeMethods.PickUiFont(9.5f, FontStyle.Regular);

            Label lbl = new Label();
            lbl.Left = 16;
            lbl.Top = 14;
            lbl.Width = 428;
            lbl.Height = legacyOsNotice ? 96 : 44;
            if (legacyOsNotice)
            {
                lbl.Text = "检测到当前为 " + NativeMethods.OsFriendlyName() +
                           (Environment.Is64BitOperatingSystem ? " (64位)" : " (32位)") + "。\r\n" +
                           ("客户端 JFZR.exe 可在本机原生流畅运行，但内置 64 位 Java 25 服务端需 64 位 " +
                            "Windows 7 SP1 及以上系统。\r\n") +
                           "请输入局域网/云端服务端 IP（如 192.168.1.100）直接联机开玩：";
            }
            else
            {
                lbl.Text = "输入局域网/远程服务器 IP（留空或填 127.0.0.1 恢复本机离线单机模式）：";
            }

            TextBox box = new TextBox();
            box.Left = 16;
            box.Top = legacyOsNotice ? 118 : 66;
            box.Width = 428;
            if (string.IsNullOrEmpty(currentHost))
            {
                if (legacyOsNotice)
                {
                    box.Text = "";
                }
                else
                {
                    box.Text = "127.0.0.1";
                }
            }
            else
            {
                box.Text = currentHost;
            }

            Button ok = new Button();
            ok.Text = "确定";
            ok.Left = 276;
            ok.Top = legacyOsNotice ? 168 : 114;
            ok.Width = 80;
            ok.DialogResult = DialogResult.OK;

            Button cancel = new Button();
            cancel.Text = "取消";
            cancel.Left = 364;
            cancel.Top = legacyOsNotice ? 168 : 114;
            cancel.Width = 80;
            cancel.DialogResult = DialogResult.Cancel;

            dlg.Controls.AddRange(new Control[] { lbl, box, ok, cancel });
            dlg.AcceptButton = ok;
            dlg.CancelButton = cancel;
            return dlg.ShowDialog() == DialogResult.OK ? box.Text.Trim() : null;
        }
    }
}
}
