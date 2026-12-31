// 【模块职责】选择命令行模式和主线程入口。
// 【上游入口与下游输出】窗口事件驱动 Connection 向授权服务 api/ 发请求，结果回传界面。
// 【线程模型与不变量】UI 更新与后台请求分离，旧连接流不能当作当前响应；不写真实存档。
// 【安全修改指南（供人类与轻量 AI 阅读）】改传输约定须用 IsolatedTransport 夹具复核，不连接真实账户。
using System;
using System.Collections;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Net;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Json = System.Collections.Generic.Dictionary<string, object>;

namespace Kritika
{
// Standalone Windows Desktop GM Management App (C# 5 / .NET Framework 4.0+, zero third-party deps).
internal sealed partial class GMApp : Form
{
    static readonly Color Night = Color.FromArgb(16, 21, 24), Slate = Color.FromArgb(24, 34, 38);
    static readonly Color Mint = Color.FromArgb(172, 246, 165), Amber = Color.FromArgb(245, 194, 107);
    static readonly string[] Keys = { "live",  "players", "characters", "fairplay", "tuning",
                                      "world", "backups", "audit",      "patches",  "bans" };
    static readonly string[] Titles = { "运行总览", "在线会话", "角色档案", "公平性记录", "参数倍率",
                                        "活跃场景", "备份校验", "访问审计", "补丁清单",   "封禁列表" };
    readonly string bookmarks =
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "KritikaViewer",
                     "servers.txt");
    readonly ComboBox server = new ComboBox();
    readonly TextBox user = new TextBox(), password = new TextBox(), search = new TextBox();
    readonly Button login = new Button(), refresh = new Button(), lab = new Button(), gmBtn = new Button(),
                    backupBtn = new Button(), readOnlyLockBtn = new Button();
    readonly Button[] tabs = new Button[10];
    readonly DataGridView grid = new DataGridView();
    readonly Label info = new Label(), title = new Label();
    readonly Plot live = new Plot();
    int selected, generation, revision;
    Connection active;
    bool clientReadOnlyLock;
    volatile bool quitting;

    public GMApp()
    {
        Connection.EnsureTlsPolicy();
        Text = "Kritika  /  GM 实时运营管理端";
        AutoScaleMode = AutoScaleMode.Dpi;
        StartPosition = FormStartPosition.CenterScreen;
        Size = new Size(1280, 780);
        MinimumSize = new Size(880, 600);
        Font = PickUiFont(10f, FontStyle.Regular);
        BackColor = Night;
        ForeColor = Color.White;
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        info.Text = "输入本次启动管理员口令连接自建服。仅收藏地址，不保存口令。";
        FlowLayoutPanel top = CreateConnectionBar();
        AttachReadOnlyLockButton(top);
        FlowLayoutPanel nav = CreateNavigation();
        Panel surface = CreateMainSurface();
        info.Dock = DockStyle.Bottom;
        info.Height = 44;
        info.Padding = new Padding(18, 8, 0, 0);
        info.DoubleClick += delegate
        {
            MessageBox.Show(this, GmViewDiagnostics.Summary(), "本机界面诊断");
        };
        Controls.Add(surface);
        Controls.Add(nav);
        Controls.Add(info);
        Controls.Add(top);
        FormClosing += delegate
        {
            quitting = true;
            Disconnect();
        };
        AcceptButton = login;
    }

    void AttachReadOnlyLockButton(FlowLayoutPanel top)
    {
        Style(readOnlyLockBtn, "只读锁：关");
        readOnlyLockBtn.Width = 116;
        readOnlyLockBtn.AccessibleName = "ClientReadOnlyLock";
        readOnlyLockBtn.Click += delegate
        {
            ToggleReadOnlyLock();
        };
        UpdateReadOnlyLockButton();
        top.Controls.Add(readOnlyLockBtn);
    }

    void ToggleReadOnlyLock()
    {
        clientReadOnlyLock = !clientReadOnlyLock;
        if (active != null)
        {
            active.ClientReadOnlyLock = clientReadOnlyLock;
        }
        UpdateReadOnlyLockButton();
        SyncWriteButtons();
        info.Text = clientReadOnlyLock
            ? "已启用客户端只读安全锁，所有写操作入口已禁用。"
            : "已解锁读写（按服务端权限生效）。";
    }

    void UpdateReadOnlyLockButton()
    {
        readOnlyLockBtn.Text = clientReadOnlyLock ? "只读锁：开" : "只读锁：关";
        readOnlyLockBtn.ForeColor = clientReadOnlyLock ? Amber : Color.White;
        readOnlyLockBtn.FlatAppearance.BorderColor = clientReadOnlyLock ? Amber : Color.FromArgb(54, 72, 76);
    }

    void SyncWriteButtons()
    {
        bool serverCanWrite = active != null && active.ServerCanWrite;
        bool canWrite = active != null && active.CanWrite;
        gmBtn.Visible = serverCanWrite;
        gmBtn.Enabled = canWrite;
        backupBtn.Visible = serverCanWrite && active.Role == "SUPER_ADMIN" && selected == 6;
        backupBtn.Enabled = canWrite;
    }
    [STAThread]
    static void Main(string[] args)
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        if (args.Length > 0 && args[0] == "--guides")
        {
            Application.Run(new GuideWindow(args.Length == 2 ? args[1] : null));
            return;
        }
        Application.Run(new GMApp());
    }
}
}
