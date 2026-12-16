// 【模块职责】提供本机 GM WinForms 窗口、连接状态与事件/诊断展示。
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
// 只统计当前进程内的三类界面回退。没有异常参数，不能读取配置、路径、用户输入或响应。
internal static class GmViewDiagnostics
{
    private static long fontFallbacks;
    private static long droppedCallbacks;
    private static long unconfirmedDisconnects;

    internal static void FontFallback()
    {
        Interlocked.Increment(ref fontFallbacks);
    }

    internal static void CallbackUnavailable()
    {
        Interlocked.Increment(ref droppedCallbacks);
    }

    internal static void DisconnectUnconfirmed()
    {
        Interlocked.Increment(ref unconfirmedDisconnects);
    }

    // 后台线程和 UI 线程并发计数；不持有 Form，不在回调失败时反过来调用 BeginInvoke。
    internal static string Summary()
    {
        return string.Format(System.Globalization.CultureInfo.InvariantCulture,
            "仅本次启动，未写入磁盘。\r\n字体回退：{0}\r\n界面投递失败：{1}\r\n未确认退出：{2}",
            Interlocked.Read(ref fontFallbacks), Interlocked.Read(ref droppedCallbacks),
            Interlocked.Read(ref unconfirmedDisconnects));
    }
}

// Standalone Windows Desktop GM Management App (C# 5 / .NET Framework 4.0+, zero third-party deps).
internal sealed class GMApp : Form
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
                    backupBtn = new Button();
    readonly Button[] tabs = new Button[10];
    readonly DataGridView grid = new DataGridView();
    readonly Label info = new Label(), title = new Label();
    readonly Plot live = new Plot();
    int selected, generation, revision;
    Connection active;
    volatile bool quitting;

    internal sealed class Connection
    {
        public readonly Uri Root;
        public readonly CookieContainer Cookies = new CookieContainer();
        public volatile HttpWebRequest Stream;
        public volatile bool Stopped;
        public string Role, Csrf, Mode;
        public bool Practice
        {
            get {
                return Role == "SUPER_ADMIN" && Mode == "isolated-fixture";
            }
        }
        public bool CanWrite
        {
            get {
                return (Role == "SUPER_ADMIN" || Role == "GM_OPERATOR") && Mode == "read-write";
            }
        }
        public Connection(Uri root)
        {
            Root = root;
        }
        public HttpWebRequest Request(string suffix)
        {
            var request = (HttpWebRequest)WebRequest.Create(new Uri(Root, "api/" + suffix));
            request.Proxy = null;
            request.AllowAutoRedirect = false;
            request.Timeout = request.ReadWriteTimeout = 8000;
            request.CookieContainer = Cookies;
            request.ServicePoint.ConnectionLimit = 6;
            return request;
        }
        public Json Call(string path, string form)
        {
            var request = Request(path);
            if (form != null)
            {
                request.Method = "POST";
                request.ContentType = "application/x-www-form-urlencoded";
                if (Csrf != null)
                {
                    request.Headers.Add("X-P9-CSRF", Csrf);
                }

                var payload = Encoding.UTF8.GetBytes(form);
                request.ContentLength = payload.Length;
                using (Stream uploadStream = request.GetRequestStream())
                {
                    uploadStream.Write(payload, 0, payload.Length);
                }
            }
            using (var reply = request.GetResponse())
            {
                using (var responseReader = new StreamReader(reply.GetResponseStream(), Encoding.UTF8))
                {
                    return Decode(responseReader.ReadToEnd());
                }
            }
        }
    }
    static Json Decode(string json)
    {
        return new JavaScriptSerializer().Deserialize<Json>(json);
    }
    static string Url(string value)
    {
        return Uri.EscapeDataString(value ?? "");
    }
    static bool IsAllowedHost(string host)
    {
        if (host == "127.0.0.1" || host == "localhost")
        {
            return true;
        }

        IPAddress ip;
        if (!IPAddress.TryParse(host, out ip) ||
            ip.AddressFamily != System.Net.Sockets.AddressFamily.InterNetwork)
        {
            return false;
        }

        byte[] octets = ip.GetAddressBytes();
        return octets[0] == 10 || (octets[0] == 192 && octets[1] == 168) ||
               (octets[0] == 172 && octets[1] >= 16 && octets[1] <= 31);
    }
    static Uri ParseServer(string input)
    {
        Uri endpoint;
        if (!Uri.TryCreate(input.Trim(), UriKind.Absolute, out endpoint) || endpoint.Scheme != "http" ||
            !IsAllowedHost(endpoint.Host) || endpoint.Port < 1024 || endpoint.UserInfo != "" ||
            endpoint.PathAndQuery != "/" || endpoint.Fragment != "")
        {
            throw new FormatException("仅接受本机或局域网地址（如 http://127.0.0.1:28080/ 或 192.168.x.x）");
        }

        return endpoint;
    }
    static void Style(Button button, string text)
    {
        button.Text = text;
        button.Width = 112;
        button.Height = 35;
        button.BackColor = Slate;
        button.ForeColor = Color.White;
        button.FlatStyle = FlatStyle.Flat;
        button.FlatAppearance.BorderColor = Color.FromArgb(54, 72, 76);
        button.Cursor = Cursors.Hand;
    }
    static void StyleInput(Control control, int width, string text)
    {
        control.Text = text;
        control.Width = width;
        control.BackColor = Night;
        control.ForeColor = Color.White;
        control.Margin = new Padding(4, 7, 4, 0);
    }
    static Font PickUiFont(float size, FontStyle style)
    {
        string[] candidates = { "Microsoft YaHei UI", "Microsoft YaHei", "SimSun", "Tahoma" };
        try
        {
            using (var installed = new System.Drawing.Text.InstalledFontCollection())
            {
                Font matchingFont = FindInstalledFont(installed, candidates, size, style);
                if (matchingFont != null)
                {
                    return matchingFont;
                }
            }
        }
        catch
        {
            GmViewDiagnostics.FontFallback();
        }
        return new Font(SystemFonts.MessageBoxFont.FontFamily, size, style);
    }

    static Font FindInstalledFont(System.Drawing.Text.InstalledFontCollection installed,
        string[] candidates, float size, FontStyle style)
    {
        foreach (string want in candidates)
        {
            foreach (FontFamily fam in installed.Families)
            {
                if (string.Equals(fam.Name, want, StringComparison.OrdinalIgnoreCase))
                {
                    return new Font(want, size, style);
                }
            }
        }
        return null;
    }

    public GMApp()
    {
        Text = "Kritika  /  GM 实时运营管理端";
        AutoScaleMode = AutoScaleMode.Dpi;
        StartPosition = FormStartPosition.CenterScreen;
        Size = new Size(1280, 780);
        MinimumSize = new Size(880, 600);
        Font = PickUiFont(10f, FontStyle.Regular);
        BackColor = Night;
        ForeColor = Color.White;
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        FlowLayoutPanel top = CreateConnectionBar();
        FlowLayoutPanel nav = CreateNavigation();
        Panel surface = CreateMainSurface();
        info.Dock = DockStyle.Bottom;
        info.Height = 44;
        info.Padding = new Padding(18, 8, 0, 0);
        info.Text = "输入本次启动管理员口令连接自建服。仅收藏地址，不保存口令。";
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

    FlowLayoutPanel CreateConnectionBar()
    {
        var top = new FlowLayoutPanel { Dock = DockStyle.Top, AutoSize = true, Padding = new Padding(14),
                                        BackColor = Slate };
        var save = new Button();
        Style(save, "收藏地址");
        Style(login, "连接");
        StyleInput(server, 240, "http://127.0.0.1:28080/");
        StyleInput(user, 108, "admin");
        StyleInput(password, 195, "");
        password.UseSystemPasswordChar = true;
        server.AccessibleName = "服务器地址";
        user.AccessibleName = "账号";
        password.AccessibleName = "管理员口令";
        top.Controls.AddRange(new Control[] { server, save, user, password, login });
        LoadBookmarks();
        save.Click += delegate
        {
            SaveBookmark();
        };
        login.Click += delegate
        {
            Link();
        };
        return top;
    }

    FlowLayoutPanel CreateNavigation()
    {
        var nav = new FlowLayoutPanel { Dock = DockStyle.Left,     Width = 188,
                                        Padding = new Padding(10), FlowDirection = FlowDirection.TopDown,
                                        WrapContents = false,      AutoScroll = true };
        for (int tabIndex = 0; tabIndex < tabs.Length; tabIndex++)
        {
            int capturedTabIndex = tabIndex;
            var tabButton = tabs[tabIndex] = new Button();
            string num = (capturedTabIndex < 9 ? "0" : "") + (capturedTabIndex + 1);
            Style(tabButton, "  " + num + "   " + Titles[tabIndex]);
            tabButton.Width = 150;
            tabButton.Height = 42;
            tabButton.Enabled = false;
            tabButton.TextAlign = ContentAlignment.MiddleLeft;
            tabButton.Click += delegate
            {
                SelectTab(capturedTabIndex);
            };
            nav.Controls.Add(tabButton);
        }
        return nav;
    }

    Panel CreateMainSurface()
    {
        var surface = new Panel { Dock = DockStyle.Fill, Padding = new Padding(18) };
        FlowLayoutPanel bar = CreateActionBar();
        live.Dock = DockStyle.Top;
        live.Height = 176;
        SetupGrid();
        surface.Controls.Add(grid);
        surface.Controls.Add(live);
        surface.Controls.Add(bar);
        return surface;
    }

    FlowLayoutPanel CreateActionBar()
    {
        var bar =
            new FlowLayoutPanel { Dock = DockStyle.Top, AutoSize = true, Padding = new Padding(0, 0, 0, 12) };
        title.Font = new Font(Font.FontFamily, 16, FontStyle.Bold);
        title.AutoSize = true;
        title.ForeColor = Mint;
        title.Margin = new Padding(0, 4, 20, 0);
        title.Text = "GM 实时管理控制台";
        StyleInput(search, 215, "");
        search.AccessibleName = "角色名或 ID";
        search.Visible = false;
        Style(refresh, "刷新");
        refresh.Enabled = false;
        refresh.Click += delegate
        {
            ReadView(null);
        };
        Style(gmBtn, "GM 操作");
        gmBtn.Visible = false;
        gmBtn.ForeColor = Mint;
        gmBtn.FlatAppearance.BorderColor = Mint;
        gmBtn.Click += delegate
        {
            OpenGmDialog();
        };
        Style(backupBtn, "立即备份 WAL");
        backupBtn.Width = 124;
        backupBtn.Visible = false;
        backupBtn.ForeColor = Amber;
        backupBtn.Click += delegate
        {
            RunQuickGm("action=backup", "在线 WAL 备份");
        };
        Style(lab, "隔离演练");
        lab.Visible = false;
        lab.Click += delegate
        {
            Rehearse(null);
        };
        bar.Controls.AddRange(new Control[] { title, search, refresh, gmBtn, backupBtn, lab });
        return bar;
    }

    void SetupGrid()
    {
        grid.Dock = DockStyle.Fill;
        grid.AllowUserToAddRows = false;
        grid.AllowUserToDeleteRows = false;
        grid.ReadOnly = true;
        grid.RowHeadersVisible = false;
        grid.BorderStyle = BorderStyle.None;
        grid.SelectionMode = DataGridViewSelectionMode.FullRowSelect;
        grid.MultiSelect = false;
        grid.AutoSizeColumnsMode = DataGridViewAutoSizeColumnsMode.DisplayedCells;
        grid.BackgroundColor = Night;
        grid.DefaultCellStyle.BackColor = Slate;
        grid.GridColor = Night;
        grid.DefaultCellStyle.ForeColor = Color.WhiteSmoke;
        grid.DefaultCellStyle.SelectionBackColor = Color.Teal;
        grid.EnableHeadersVisualStyles = false;
        grid.RowTemplate.Height = 35;
        grid.ColumnHeadersDefaultCellStyle.BackColor = Color.FromArgb(37, 51, 56);
        grid.ColumnHeadersDefaultCellStyle.ForeColor = Mint;
        grid.CellDoubleClick += (sender, eventArgs) =>
        {
            if (eventArgs.RowIndex >= 0 && selected == 6 && grid.Columns.Contains("manifest") &&
                active != null && active.Role == "SUPER_ADMIN")
            {
                ReadView(Convert.ToString(grid.Rows[eventArgs.RowIndex].Cells["manifest"].Value));
            }

            if (eventArgs.RowIndex >= 0 && (selected == 1 || selected == 2) && grid.Columns.Contains("id") &&
                !grid.Columns.Contains("slot_index"))
            {
                ReadView(Convert.ToString(grid.Rows[eventArgs.RowIndex].Cells["id"].Value));
            }
        };
    }
    string SelectedCell(string col)
    {
        if (grid.CurrentRow == null || !grid.Columns.Contains(col))
        {
            return "";
        }

        var cellValue = grid.CurrentRow.Cells[col].Value;
        return cellValue == null ? "" : Convert.ToString(cellValue);
    }
    void LoadBookmarks()
    {
        try
        {
            if (File.Exists(bookmarks))
            {
                foreach (var address in File.ReadAllLines(bookmarks))
                {
                    if (server.Items.Count < 32)
                    {
                        server.Items.Add(ParseServer(address).AbsoluteUri);
                    }
                }
            }
        }
        catch (Exception)
        {
            info.Text = "地址收藏加载失败，仍可直接输入服务器地址。";
        }
    }
    void SaveBookmark()
    {
        try
        {
            string addr = ParseServer(server.Text).AbsoluteUri;
            if (!server.Items.Contains(addr) && server.Items.Count < 32)
            {
                server.Items.Add(addr);
            }

            var list = new List<string>();
            foreach (string address in server.Items)
            {
                list.Add(address);
            }

            Directory.CreateDirectory(Path.GetDirectoryName(bookmarks));
            File.WriteAllLines(bookmarks, list);
            info.Text = "已保存服务器地址";
        }
        catch (Exception)
        {
            info.Text = "无法收藏：请检查本机或局域网地址格式。";
        }
    }
    void Post(int id, Action callback)
    {
        if (quitting || IsDisposed)
        {
            return;
        }

        try
        {
            BeginInvoke((Action)delegate {
                if (!quitting && generation == id)
                {
                    callback();
                }
            });
        }
        catch (InvalidOperationException)
        {
            GmViewDiagnostics.CallbackUnavailable();
        }
    }
    static string Error(Exception error)
    {
        var web = error as WebException;
        if (web == null || web.Response == null)
        {
            return "连接失败。请核对服务器地址与启动状态。";
        }

        using (var response = (HttpWebResponse)web.Response)
        {
            if ((int)response.StatusCode == 403)
            {
                return "当前身份或模式无权执行此操作。";
            }

            if ((int)response.StatusCode == 401)
            {
                return "凭据无效或会话已过期。";
            }

            if ((int)response.StatusCode == 400)
            {
                return "参数校验未通过，请核对输入范围。";
            }

            if ((int)response.StatusCode == 429)
            {
                return "请求频繁，请稍后重试。";
            }

            return "HTTP " + (int)response.StatusCode;
        }
    }
    void Link()
    {
        if (active != null)
        {
            Disconnect();
            return;
        }
        Connection connection;
        try
        {
            connection = new Connection(ParseServer(server.Text));
        }
        catch (FormatException error)
        {
            info.Text = error.Message;
            return;
        }
        int id = ++generation;
        login.Enabled = false;
        string form = "user=" + Url(user.Text) + "&password=" + Url(password.Text);
        password.Clear();
        ThreadPool.QueueUserWorkItem(delegate {
            try
            {
                var result = connection.Call("login", form);
                connection.Role = (string)result["role"];
                connection.Csrf = (string)result["csrf"];
                connection.Mode = (string)result["mode"];
                Post(id, delegate {
                    active = connection;
                    lab.Visible = connection.Practice;
                    lab.Enabled = true;
                    gmBtn.Visible = connection.CanWrite;
                    gmBtn.Enabled = connection.CanWrite;
                    login.Enabled = refresh.Enabled = true;
                    login.Text = "退出";
                    AcceptButton = refresh;
                    user.Enabled = server.Enabled = password.Enabled = false;
                    for (int tabIndex = 0; tabIndex < tabs.Length; tabIndex++)
                    {
                        tabs[tabIndex].Enabled = connection.Role != "VIEWER" || tabIndex == 0 ||
                                                 tabIndex == 4 || tabIndex == 5 || tabIndex == 8;
                    }

                    SelectTab(0);
                    ThreadPool.QueueUserWorkItem(delegate
                    {
                        Listen(connection, id);
                    });
                });
            }
            catch (Exception error)
            {
                string msg = Error(error);
                Post(id, delegate {
                    login.Enabled = true;
                    info.Text = msg;
                });
            }
        });
    }
    void Disconnect()
    {
        ++generation;
        var connection = active;
        active = null;
        if (connection != null)
        {
            connection.Stopped = true;
            var eventStream = connection.Stream;
            if (eventStream != null)
            {
                eventStream.Abort();
            }

            ThreadPool.QueueUserWorkItem(delegate {
                try
                {
                    connection.Call("logout", "");
                }
                catch (WebException error)
                {
                    GmViewDiagnostics.DisconnectUnconfirmed();
                    Error(error);
                }
                catch (Exception)
                {
                    GmViewDiagnostics.DisconnectUnconfirmed();
                }
            });
        }
        login.Enabled = user.Enabled = password.Enabled = server.Enabled = true;
        login.Text = "连接";
        AcceptButton = login;
        foreach (var tabButton in tabs)
        {
            tabButton.Enabled = false;
        }

        lab.Visible = gmBtn.Visible = backupBtn.Visible = false;
        info.Text = "已断开";
        refresh.Enabled = false;
        grid.Columns.Clear();
        live.Clear();
    }
    void SelectTab(int tabIndex)
    {
        selected = tabIndex;
        title.Text = Titles[tabIndex];
        search.Visible = tabIndex == 2;
        live.Visible = tabIndex == 0;
        backupBtn.Visible = active != null && active.CanWrite && active.Role == "SUPER_ADMIN" && tabIndex == 6;
        for (int buttonIndex = 0; buttonIndex < tabs.Length; buttonIndex++)
        {
            tabs[buttonIndex].ForeColor = buttonIndex == tabIndex ? Mint : Color.WhiteSmoke;
        }

        ReadView(null);
    }
    void ReadView(string detailKey)
    {
        int id = generation, revisionAtRequest = ++revision;
        var connection = active;
        if (connection == null)
        {
            return;
        }

        string view;
        if (detailKey == null)
        {
            view = Keys[selected];
        }
        else
        {
            view = (selected == 6 ? "inspect&manifest=" : "inventory&id=") + Url(detailKey);
        };
        if (selected == 2 && detailKey == null)
        {
            view += "&q=" + Url(search.Text);
        }

        grid.Columns.Clear();
        info.Text = "读取中…";
        ThreadPool.QueueUserWorkItem(delegate {
            try
            {
                var result = connection.Call("view?view=" + view, null);
                Post(id, delegate {
                    if (revisionAtRequest == revision)
                    {
                        Render((IEnumerable)result["rows"]);
                    }
                });
            }
            catch (Exception error)
            {
                string msg = Error(error);
                Post(id, delegate
                {
                    info.Text = msg;
                });
            }
        });
    }
    void Render(IEnumerable rows)
    {
        grid.Columns.Clear();
        foreach (Json row in rows)
        {
            foreach (string columnName in row.Keys)
            {
                if (!grid.Columns.Contains(columnName))
                {
                    grid.Columns.Add(columnName, columnName);
                }
            }

            int rowIndex = grid.Rows.Add();
            foreach (var entry in row)
            {
                grid.Rows[rowIndex].Cells[entry.Key].Value = entry.Value;
            }
        }
        string modeTxt;
        if (active.Practice)
        {
            modeTxt = "临时演练";
        }
        else
        {
            if (active.CanWrite)
            {
                modeTxt = "GM 读写";
            }
            else
            {
                modeTxt = "只读";
            }
        };
        string selectionHint;
        if (selected == 1 || selected == 2)
        {
            selectionHint = " · 双击角色查看背包";
        }
        else
        {
            if (selected == 6 && active.Role == "SUPER_ADMIN" && grid.Columns.Contains("manifest"))
            {
                selectionHint = " · 双击清单逐块复核";
            }
            else
            {
                selectionHint = "";
            }
        }
        info.Text = active.Role + " · " + modeTxt + " · " + grid.Rows.Count + " 条记录 · " +
                    DateTime.Now.ToLongTimeString() + (selectionHint);
    }
    void RunQuickGm(string form, string label)
    {
        int id = generation;
        var connection = active;
        if (connection == null || !connection.CanWrite)
        {
            return;
        }

        gmBtn.Enabled = backupBtn.Enabled = false;
        info.Text = "正在执行 " + label + "…";
        ThreadPool.QueueUserWorkItem(delegate {
            try
            {
                Json res = connection.Call("gm", form);
                Post(id, delegate {
                    gmBtn.Enabled = backupBtn.Enabled = true;
                    ReadView(null);
                    info.Text = label + " 已完成 · 审计 #" +
                                (res.ContainsKey("auditId") ? Convert.ToString(res["auditId"]) : "OK");
                });
            }
            catch (Exception error)
            {
                string msg = Error(error);
                Post(id, delegate {
                    gmBtn.Enabled = backupBtn.Enabled = true;
                    info.Text = label + " 失败：" + msg;
                });
            }
        });
    }
    void OpenGmDialog()
    {
        var connection = active;
        if (connection == null || !connection.CanWrite)
        {
            return;
        }

        List<string> operations;
        List<string> names;
        BuildGmOperations(connection.Role, out operations, out names);
        int defaultOperation = GetDefaultGmOperation(connection.Role);
        var selectedValues = new GmSelection
        {
            Id = SelectedCell("id"),
            Owner = SelectedCell("owner"),
            Key = SelectedCell("key"),
            Value = SelectedCell("default"),
            RollbackToken = SelectedCell("rollback_token"),
            Level = SelectedCell("level"),
            Gold = SelectedCell("gold")
        };
        ShowGmDialog(connection.Role, operations, names, defaultOperation, selectedValues);
    }

    static void BuildGmOperations(string role, out List<string> operations, out List<string> names)
    {
        operations = new List<string> { "edit_character", "send_mail", "recall_mail", "rates",    "kick",
                                     "mute",           "ban",       "unban",       "broadcast" };
        names = new List<string> { "编辑角色（等级/金币/点券/VIP）",
                                       "GM 发放邮件/道具（0=全服）",
                                       "撤回未领 GM 邮件",
                                       "热更新倍率/公平性阈值",
                                       "在线踢人下线",
                                       "禁言 / 解禁",
                                       "封禁账号/角色/IP",
                                       "按编号一键解封",
                                       "全服系统广播" };
        if (role == "SUPER_ADMIN")
        {
            operations.Add("backup");
            names.Add("立即执行在线 WAL 备份");
            operations.Add("rollback");
            names.Add("按回滚令牌一键撤销");
        }
    }

    int GetDefaultGmOperation(string role)
    {
        int defaultIndex = 0;
        if (selected == 4)
        {
            defaultIndex = 3;
        }
        else if (selected == 1)
        {
            defaultIndex = 4;
        }
        else if (selected == 3 || selected == 9)
        {
            defaultIndex = 6;
        }

        else if (selected == 5)
        {
            defaultIndex = 8;
        }
        else if (selected == 6 && role == "SUPER_ADMIN")
        {
            defaultIndex = 9;
        }

        else if (selected == 7 && role == "SUPER_ADMIN")
        {
            defaultIndex = 10;
        }

        return defaultIndex;
    }

    sealed class GmSelection
    {
        public string Id, Owner, Key, Value, RollbackToken, Level, Gold;
    }

    void ShowGmDialog(string role, List<string> operations, List<string> names,
        int defaultOperation, GmSelection selectedValues)
    {
        using (var dialog = new Form())
        {
            dialog.Text = "Kritika GM 实时控制台 · " + role;
            dialog.Size = new Size(680, 450);
            dialog.BackColor = Night;
            dialog.ForeColor = Mint;
            dialog.Font = Font;
            dialog.StartPosition = FormStartPosition.CenterParent;
            var root = new FlowLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(16) };
            var pick = new ComboBox { Width = 460, DropDownStyle = ComboBoxStyle.DropDownList };
            pick.Items.AddRange(names.ToArray());
            pick.SelectedIndex = Math.Min(defaultOperation, names.Count - 1);
            var fields = new FlowLayoutPanel { Width = 610, Height = 265, AutoScroll = true };
            var go = new Button { DialogResult = DialogResult.OK };
            Style(go, "立即执行");
            go.ForeColor = Mint;
            var cancel = new Button { DialogResult = DialogResult.Cancel };
            Style(cancel, "取消");
            var inputs = new Dictionary<string, Control>();
            Action<string, string, string> addBox = (key, fieldLabel, fieldValue) =>
            {
                var textField = new TextBox();
                StyleInput(textField, 170, fieldValue);
                fields.Controls.Add(new Label { Text = fieldLabel, Width = 125, Margin = new Padding(4, 9, 0, 0),
                                                ForeColor = Color.WhiteSmoke });
                inputs[key] = textField;
                fields.Controls.Add(textField);
            };
            Action<string, string, string[]> addDrop = (key, fieldLabel, items) =>
            {
                var choiceField = new ComboBox { Width = 170, DropDownStyle = ComboBoxStyle.DropDownList,
                                        BackColor = Night, ForeColor = Color.White };
                choiceField.Items.AddRange(items);
                if (choiceField.Items.Count > 0)
                {
                    choiceField.SelectedIndex = 0;
                }

                fields.Controls.Add(new Label { Text = fieldLabel, Width = 125, Margin = new Padding(4, 9, 0, 0),
                                                ForeColor = Color.WhiteSmoke });
                inputs[key] = choiceField;
                fields.Controls.Add(choiceField);
            };
            Action rebuild = delegate
            {
                fields.Controls.Clear();
                inputs.Clear();
                PopulateGmFields(operations[pick.SelectedIndex], selectedValues, fields, inputs, addBox, addDrop);
            };
            pick.SelectedIndexChanged += delegate
            {
                rebuild();
            };
            root.Controls.AddRange(new Control[] { pick, fields, go, cancel });
            dialog.Controls.Add(root);
            rebuild();
            if (dialog.ShowDialog(this) != DialogResult.OK)
            {
                return;
            }

            string action = operations[pick.SelectedIndex];
            RunQuickGm(EncodeGmForm(action, inputs), names[pick.SelectedIndex]);
        }
    }

    static void PopulateGmFields(string action, GmSelection selection, FlowLayoutPanel fields,
        Dictionary<string, Control> inputs, Action<string, string, string> addBox,
        Action<string, string, string[]> addDrop)
    {
        switch (action)
        {
        case "edit_character":
            addBox("id", "角色 ID", selection.Id != "" ? selection.Id : "1");
            addBox("level", "等级(留空不改)", selection.Level);
            addBox("gold", "金币(留空不改)", selection.Gold);
            addBox("cash_point", "点券(留空不改)", "");
            addBox("vip_step", "VIP(留空不改)", "");
            break;
        case "send_mail":
            addBox("owner", "角色 ID(0=全服)", selection.Id != "" ? selection.Id : "0");
            addBox("title", "邮件标题", "GM 发放奖励");
            addBox("message", "邮件正文", "自建服管理员发放");
            addBox("gold", "附带金币", "0");
            addBox("item", "物品 ID(可空)", "");
            addBox("qty", "物品数量", "1");
            break;
        case "recall_mail":
            addBox("mail_id", "邮件 ID", "");
            break;
        case "rates":
            PopulateRateFields(selection, inputs, addBox, addDrop);
            break;
        case "kick":
            addDrop("target_type", "目标类型", new string[] { "CHARACTER", "ACCOUNT", "IP" });
            addBox("target_value", "目标标识", selection.Id);
            break;
        case "mute":
            addBox("id", "角色 ID", selection.Id != "" ? selection.Id : "1");
            addBox("seconds", "禁言秒(0=解禁)", "300");
            break;
        case "ban":
            addDrop("target_type", "封禁类型", new string[] { "ACCOUNT", "CHARACTER", "IP" });
            addBox("target_value", "目标标识", selection.Owner != "" ? selection.Owner : selection.Id);
            addBox("duration", "时长秒(0=永久)", "3600");
            addBox("reason", "封禁原因", "公平性校验/GM 处置");
            break;
        case "unban":
            addBox("ban_id", "封禁记录 ID", selection.Id);
            break;
        case "broadcast":
            addBox("message", "全服公告", "服务器运行正常，祝游戏愉快！");
            break;
        case "backup":
            fields.Controls.Add(new Label {
                Width = 560, Height = 60, ForeColor = Color.WhiteSmoke,
                Text = "将通过 SaveGuardian 立即执行在线去重 WAL 备份快照，不中断玩家连接。"
            });
            break;
        case "rollback":
            addBox("token", "回滚令牌", selection.RollbackToken);
            break;
        }
    }

    static void PopulateRateFields(GmSelection selection, Dictionary<string, Control> inputs,
        Action<string, string, string> addBox, Action<string, string, string[]> addDrop)
    {
        addDrop("key", "配置项",
                new string[] { "experience", "gold", "drop", "enhance", "raid", "water", "fishing",
                               "fatigue", "enforce", "observe", "correct", "quarantine",
                               "suspend" });
        if (selection.Key != "")
        {
            var choiceField = (ComboBox)inputs["key"];
            int choiceIndex = choiceField.Items.IndexOf(selection.Key);
            if (choiceIndex >= 0)
            {
                choiceField.SelectedIndex = choiceIndex;
            }
        }
        addBox("value", "新数值", selection.Value != "" ? selection.Value : "1");
    }

    static string EncodeGmForm(string action, Dictionary<string, Control> inputs)
    {
        var formData = new StringBuilder("action=" + Url(action));
        foreach (var entry in inputs)
        {
            string fieldValue = entry.Value.Text.Trim();
            if (action == "edit_character" && entry.Key != "id" && fieldValue == "")
            {
                continue;
            }

            formData.Append("&").Append(entry.Key).Append("=").Append(Url(fieldValue));
        }
        return formData.ToString();
    }

    void Rehearse(string command)
    {
        int id = generation;
        var connection = active;
        if (connection == null || !connection.Practice || !lab.Enabled)
        {
            return;
        }

        lab.Enabled = false;
        ThreadPool.QueueUserWorkItem(delegate {
            try
            {
                Json labState = connection.Call("lab", command);
                Post(id, delegate {
                    lab.Enabled = true;
                    if (command != null)
                    {
                        ReadView(null);
                        info.Text =
                            "演练已提交 · 版本 " + labState["revision"] + " · 操作链 " + labState["chain"];
                        return;
                    }
                    string form = Worksheet(labState);
                    if (form != null && connection == active)
                    {
                        Rehearse(form);
                    }
                });
            }
            catch (Exception error)
            {
                string msg = Error(error);
                Post(id, delegate {
                    lab.Enabled = true;
                    info.Text = msg + " 请重新核对版本。";
                });
            }
        });
    }
    string Worksheet(Json data)
    {
        var labels = new string[] { "角色数值", "发放邮件", "撤回邮件", "禁言 / 解除", "保存快照", "恢复快照" };
        var operations = new string[] { "edit", "mail", "recall", "mute", "save", "restore" };
        var people = new List<Json>();
        foreach (Json person in (IEnumerable)data["players"])
        {
            people.Add(person);
        }

        using (var dialog = new Form())
        {
            dialog.Text = "隔离演练 · 只含临时测试数据 · 版本 " + data["revision"];
            dialog.Size = new Size(660, 405);
            dialog.BackColor = Night;
            dialog.ForeColor = Mint;
            dialog.Font = Font;
            dialog.StartPosition = FormStartPosition.CenterParent;
            var bar = new FlowLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(16) };
            var mode = new ComboBox { Width = 210, DropDownStyle = ComboBoxStyle.DropDownList };
            var owner = new ComboBox { Width = 232, DropDownStyle = ComboBoxStyle.DropDownList };
            foreach (var person in people)
            {
                owner.Items.Add(person["name"]);
            }
            owner.SelectedIndex = 0;
            mode.Items.AddRange(labels);
            mode.SelectedIndex = 0;
            var fields = new FlowLayoutPanel { Width = 570, Height = 200, AutoScroll = true };
            var ok = new Button { DialogResult = DialogResult.OK };
            Style(ok, "确认演练");
            var values = new Dictionary<string, Control>();
            var options = new List<string>();
            Action bind = delegate
            {
                BindWorksheetFields(data, fields, mode, owner, people, ok, values, options);
            };
            mode.SelectedIndexChanged += delegate
            {
                bind();
            };
            owner.SelectedIndexChanged += delegate
            {
                bind();
            };
            bar.Controls.AddRange(new Control[] { mode, owner, fields, ok });
            dialog.Controls.Add(bar);
            bind();
            if (dialog.ShowDialog(this) != DialogResult.OK)
            {
                return null;
            }

            return EncodeWorksheet(data, operations[mode.SelectedIndex],
                                   people[owner.SelectedIndex], values, options);
        }
    }

    static void BindWorksheetFields(Json data, FlowLayoutPanel fields, ComboBox mode, ComboBox owner,
        List<Json> people, Button ok, Dictionary<string, Control> values, List<string> options)
    {
        fields.Controls.Clear();
        values.Clear();
        options.Clear();
        int actionIndex = mode.SelectedIndex;
        owner.Enabled = actionIndex < 4;
        var person = people[owner.SelectedIndex];
        Action<string, string, object> box = (key, label, initialValue) =>
        {
            var field = new TextBox();
            StyleInput(field, 136, Convert.ToString(initialValue));
            fields.Controls.Add(
                new Label { Text = label, Width = 108, Margin = new Padding(4, 9, 0, 0) });
            values.Add(key, field);
            fields.Controls.Add(field);
        };
        ok.Enabled = true;
        if (actionIndex == 0)
        {
            box("level", "等级", person["level"]);
            box("gold", "金币", person["gold"]);
            box("points", "点券", person["cash_point"]);
            box("vip", "VIP", person["vip_step"]);
            box("fatigue", "疲劳", person["fatigue"]);
        }
        else if (actionIndex == 1)
        {
            box("item", "物品 ID", "Potion");
            box("qty", "数量 1–99", 1);
        }
        else if (actionIndex == 3)
        {
            box("seconds", "秒，0 解禁", 90);
        }

        else if (actionIndex == 4)
        {
            fields.Controls.Add(
                new Label { Width = 475, Height = 90,
                            Text = "保存样例角色、点券、禁言状态与邮件。审计链不可回退。" });
        }

        else
        {
            AddWorksheetPickList(data, person, actionIndex, fields, ok, values, options);
        }
    }

    static void AddWorksheetPickList(Json data, Json person, int actionIndex, FlowLayoutPanel fields,
        Button ok, Dictionary<string, Control> values, List<string> options)
    {
        var list = new ComboBox { Width = 488, DropDownStyle = ComboBoxStyle.DropDownList };
        if (actionIndex == 2)
        {
            foreach (Json message in (IEnumerable)data["mail"])
            {
                if (!message["owner"].Equals(person["id"]) || !message["claimed"].Equals(0) ||
                    !message["deleted"].Equals(0))
                {
                    continue;
                }

                options.Add(Convert.ToString(message["id"]));
                list.Items.Add("#" + message["id"] + " " + message["item"] + " × " +
                               message["quantity"]);
            }
        }
        else
        {
            foreach (string restorePoint in (IEnumerable)data["points"])
            {
                options.Add(restorePoint);
                list.Items.Add(restorePoint);
            }
        }

        ok.Enabled = options.Count > 0;
        fields.Controls.Add(list);
        if (ok.Enabled)
        {
            list.SelectedIndex = 0;
        }

        values[actionIndex == 2 ? "mail" : "point"] = list;
    }

    static string EncodeWorksheet(Json data, string action, Json person,
        Dictionary<string, Control> values, List<string> options)
    {
        string form = "revision=" + data["revision"] + "&action=" + action + "&owner=" + person["id"];
        foreach (var entry in values)
        {
            var list = entry.Value as ComboBox;
            form +=
                "&" + entry.Key + "=" + Url(list == null ? entry.Value.Text : options[list.SelectedIndex]);
        }
        return form;
    }

    void Listen(Connection connection, int id)
    {
        int backoff = 1000;
        while (!connection.Stopped)
        {
            try
            {
                ConsumeEventStream(connection, id, ref backoff);
            }
            catch (Exception exception)
            {
                string error = Error(exception);
                if (error.StartsWith("凭据", StringComparison.Ordinal))
                {
                    Post(id, delegate {
                        Disconnect();
                        info.Text = error;
                    });
                    return;
                }
                Post(id, delegate
                {
                    info.Text = error + " 自动重连中。";
                });
            }
            if (!connection.Stopped)
            {
                Thread.Sleep(backoff);
                backoff = Math.Min(15000, backoff * 2);
            }
        }
    }
    void ConsumeEventStream(Connection connection, int id, ref int backoff)
    {
        var eventRequest = connection.Request("events");
        connection.Stream = eventRequest;
        using (var reply = eventRequest.GetResponse())
        {
            using (var lines = new StreamReader(reply.GetResponseStream(), Encoding.UTF8))
            {
                ProcessEventLines(connection, id, lines, ref backoff);
            }
        }
    }

    void ProcessEventLines(Connection connection, int id, StreamReader lines, ref int backoff)
    {
        string text;
        while (!connection.Stopped && (text = lines.ReadLine()) != null)
        {
            if (!text.StartsWith("data: ", StringComparison.Ordinal))
            {
                continue;
            }

            Json data = Decode(text.Substring(6));
            backoff = 1000;
            Post(id, delegate {
                live.Add(Convert.ToInt32(data["online"]), Convert.ToInt32(data["heapMiB"]));
                if (selected == 0)
                {
                    Render(new Json[] { data });
                }
            });
        }
    }

    sealed class Plot : Control
    {
        readonly List<int> online = new List<int>(), heap = new List<int>();
        public Plot()
        {
            DoubleBuffered = true;
            BackColor = Slate;
        }
        public void Clear()
        {
            online.Clear();
            heap.Clear();
            Invalidate();
        }
        public void Add(int onlineCount, int heapMiB)
        {
            online.Add(onlineCount);
            heap.Add(heapMiB);
            if (online.Count > 40)
            {
                online.RemoveAt(0);
                heap.RemoveAt(0);
            }
            Invalidate();
        }
        protected override void OnPaint(PaintEventArgs paintEvent)
        {
            base.OnPaint(paintEvent);
            int half = Width / 2;
            PaintLine(paintEvent.Graphics, online, 12, half - 24, Mint, "在线角色");
            PaintLine(paintEvent.Graphics, heap, half + 12, half - 24, Color.LightSkyBlue, "JVM 堆 MiB");
        }
        void PaintLine(Graphics graphics, List<int> values, int left, int width, Color color, string text)
        {
            if (values.Count < 1 || width < 1)
            {
                return;
            }

            int max = 1;
            foreach (int value in values)
            {
                max = Math.Max(max, value);
            }

            using (var brush = new SolidBrush(color))

            {
                graphics.DrawString(text + "   " + values[values.Count - 1], Font, brush, left, 9);
            }

            using (var pen = new Pen(color, 2))
            {
                for (int index = 1; index < values.Count; index++)
                {
                    graphics.DrawLine(pen, left + width * (index - 1) / (values.Count - 1),
                                      Height - 13 - values[index - 1] * (Height - 65) / max,
                                      left + width * index / (values.Count - 1),
                                      Height - 13 - values[index] * (Height - 65) / max);
                }
            }
        }
    }
    [STAThread]
    static void Main()
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new GMApp());
    }
}
}
