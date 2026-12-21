// 【模块职责】启动欢迎窗。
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
            try
            {
                this.Icon = new Icon(iconPath);
            }
            catch
            {
                LocalFallbackDiagnostics.iconLoad();
            }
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
                using (FileStream fs =
                           new FileStream(splashImagePath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
                {
                    pic.Image = Image.FromStream(fs);
                }
            }
            catch
            {
                LocalFallbackDiagnostics.imageLoad();
            }
        }

        Panel footer = new Panel();
        footer.Dock = DockStyle.Fill;
        footer.BackColor = Color.FromArgb(24, 27, 36);
        footer.Padding = new Padding(14, 0, 14, 0);

        statusLabel = new Label();
        statusLabel.Dock = DockStyle.Fill;
        statusLabel.ForeColor = Color.FromArgb(235, 240, 248);
        statusLabel.Font = NativeMethods.PickUiFont(9.5f, FontStyle.Regular);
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
        if (this.IsDisposed)
        {
            return;
        }

        if (this.InvokeRequired)
        {
            try
            {
                this.BeginInvoke((Action)(delegate
                {
                    SetStatus(text);
                }));
            }
            catch
            {
                FallbackJournal.Observe(FallbackKind.Display);
            }
            return;
        }
        statusLabel.Text = text;
    }
}
}
