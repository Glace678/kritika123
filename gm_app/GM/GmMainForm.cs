// 【模块职责】字体、导航、操作栏与表格布局。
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
internal sealed partial class GMApp
{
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
        var guides = new Button();
        Style(guides, "本机职业攻略");
        guides.AccessibleName = "OpenLocalGuides";
        guides.Click += delegate
        {
            new GuideWindow(null).Show(this);
        };
        top.Controls.AddRange(new Control[] { server, save, user, password, login, guides });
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
    internal GmBatchPreviewReport PreviewActiveCommandBatch(IEnumerable<GmBatchCommandRequest> batch)
    {
        string role = active != null ? active.Role : string.Empty;
        GmBatchPreviewReport report = GmBatchAuditExporter.PreviewBatch(role, batch);
        info.Text = report.AllPassed
            ? "批量书签预演通过：" + report.AcceptedCount + "/" + report.TotalCount + " 条合法，未发送网络请求。"
            : "批量书签预演拦截：" + report.RejectedCount + "/" + report.TotalCount + " 条异常，已阻断发送。";
        return report;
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
}
}
