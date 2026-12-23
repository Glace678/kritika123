// 本机攻略窗：职业、攻略收藏和导师诊断走同一条生产 Java 入口；不需要 GM 登录。
using System;
using System.Collections;
using System.Collections.Generic;
using System.Drawing;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace Kritika
{
internal sealed class GuideWindow : Form
{
    readonly GuideProcess process = new GuideProcess();
    readonly FlowLayoutPanel controls = new FlowLayoutPanel();
    readonly ComboBox roles = Choice("GuideRoles", 165), skills = Choice("GuideSkills", 210);
    readonly TextBox command = new TextBox { AccessibleName = "GuideCommand", Width = 480,
                                             MaxLength = 24500, Text = "/build list" };
    readonly TextBox result = new TextBox { AccessibleName = "GuideResult", Dock = DockStyle.Fill,
        ReadOnly = true, Multiline = true, ScrollBars = ScrollBars.Both, WordWrap = false };
    readonly Label status = new Label { AccessibleName = "GuideStatus", Dock = DockStyle.Bottom,
                                        AutoSize = false, Height = 28, Text = "选择本机文件，然后读取职业。" };
    readonly Button run = new Button();
    GuidePaths paths;
    bool busy;

    internal GuideWindow(string config)
    {
        Text = "Kritika  /  本机职业攻略与导师";
        Font = new Font("Microsoft YaHei UI", 10);
        MinimumSize = new Size(760, 505);
        Size = new Size(960, 605);
        StartPosition = FormStartPosition.CenterScreen;
        var tip = new Label { Dock = DockStyle.Top, Height = 50, Padding = new Padding(8),
            Text = "本机职业攻略 · 原表参考，不代表推荐最优。导师使用明示的假设面板，不读取角色账号。" };
        controls.Dock = DockStyle.Top;
        controls.Height = 150;
        controls.Padding = new Padding(6);
        Add("选择文件", "GuideSetup", Setup);
        Add("读取职业", "GuideConnect", ReadRoles);
        controls.Controls.Add(roles);
        Add("参考卡", "GuideShow", delegate { Send("/build show stock"); });
        Add("我的攻略", "GuideList", delegate { Send("/build list"); });
        Add("导出当前", "GuideExport", delegate { Send("/build export"); });
        Add("导入分享", "GuideImport", delegate { PromptCommand("粘贴 KRB1 分享码", "/build import "); });
        Add("置顶攻略", "GuidePin", delegate { PromptCommand("输入“我的攻略”中的 id", "/build pin "); });
        Add("70级技能", "GuideDiscover", ReadSkills);
        controls.Controls.Add(skills);
        Add("示例导师", "GuideCoach", Coach);
        var input = new FlowLayoutPanel { Dock = DockStyle.Bottom, Height = 42, Padding = new Padding(4) };
        input.Controls.Add(command);
        run.AccessibleName = "GuideRun"; run.Text = "执行命令"; run.AutoSize = true;
        run.Click += delegate { Send(command.Text.Trim()); };
        input.Controls.Add(run);
        Controls.Add(result); Controls.Add(input); Controls.Add(status); Controls.Add(controls); Controls.Add(tip);
        roles.SelectedIndexChanged += delegate { skills.Items.Clear(); };
        FormClosed += delegate { process.Dispose(); };
        AcceptButton = run;
        paths = new GuidePaths();
        if (!String.IsNullOrWhiteSpace(config)) LoadConfig(config);
    }

    static ComboBox Choice(string name, int width)
    {
        return new ComboBox { AccessibleName = name, Width = width, DropDownStyle = ComboBoxStyle.DropDownList };
    }

    void Add(string label, string name, Action action)
    {
        var b = new Button { Text = label, AccessibleName = name, AutoSize = true };
        b.Click += delegate { action(); };
        controls.Controls.Add(b);
    }

    void LoadConfig(string config)
    {
        try { paths = GuidePaths.Load(config); paths.Validate(); status.Text = "本机配置已就绪，可读取职业。"; }
        catch (Exception e) { status.Text = e.Message; }
    }

    void Setup()
    {
        using (var form = new GuideSetupDialog(paths))
        {
            if (form.ShowDialog(this) != DialogResult.OK) return;
            paths = form.Selected;
            roles.Items.Clear(); skills.Items.Clear(); result.Clear();
            status.Text = "本机文件已选择。按「读取职业」打开登记库。";
        }
    }

    void ReadRoles()
    {
        Submit(null, null, delegate(object value) { Fill(roles, value); status.Text = roles.Items.Count + " 个原表职业"; });
    }

    void ReadSkills()
    {
        string role = Selected(roles);
        if (role == null) { status.Text = "请先读取并选择职业。"; return; }
        Submit(role, "/coach skills 70", delegate(object value) {
            Fill(skills, value); status.Text = "该职业 70 级可诊断的单段技能：" + skills.Items.Count;
        });
    }

    static void Fill(ComboBox box, object value)
    {
        box.Items.Clear();
        foreach (object entry in (IEnumerable)value) box.Items.Add(entry);
        if (box.Items.Count != 0) box.SelectedIndex = 0;
    }

    static string Selected(ComboBox box) { return box.SelectedItem as string; }

    void PromptCommand(string title, string prefix)
    {
        if (Selected(roles) == null) { status.Text = "请先选择职业。"; return; }
        using (var dialog = new Form())
        {
            dialog.Text = title; dialog.StartPosition = FormStartPosition.CenterParent;
            dialog.ClientSize = new Size(520, 105); dialog.Font = Font;
            var text = new TextBox { Left = 12, Top = 16, Width = 490, MaxLength = 24400,
                                     AccessibleName = "GuideArgument" };
            var ok = new Button { Left = 315, Top = 55, Width = 85, Text = "确定", DialogResult = DialogResult.OK };
            var cancel = new Button { Left = 414, Top = 55, Text = "取消", DialogResult = DialogResult.Cancel };
            dialog.Controls.AddRange(new Control[] { text, ok, cancel });
            dialog.AcceptButton = ok; dialog.CancelButton = cancel;
            if (dialog.ShowDialog(this) != DialogResult.OK) return;
            command.Text = prefix + text.Text.Trim();
        }
        Send(command.Text);
    }

    void Coach()
    {
        string skill = Selected(skills);
        if (skill == null) { status.Text = "先读取当前职业 70 级可诊断的技能。"; return; }
        command.Text = "/coach " + skill + " 1 70 70 1000 0.2 1.5 15 500 8";
        Send(command.Text);
    }

    void Send(string line)
    {
        string role = Selected(roles);
        if (role == null) { status.Text = "先读取并选择职业。"; return; }
        Submit(role, line, delegate(object value) {
            var output = new StringBuilder(); FormatValue(value, "", output);
            result.Text = output.ToString().TrimEnd(); status.Text = "完成 · " + role;
        });
    }

    static void FormatValue(object value, string prefix, StringBuilder dest)
    {
        var map = value as IDictionary;
        if (map != null)
        {
            foreach (DictionaryEntry pair in map)
            {
                dest.Append(prefix).Append(pair.Key).AppendLine(":");
                FormatValue(pair.Value, prefix + "  ", dest);
            }
            return;
        }
        var sequence = value as IEnumerable;
        if (sequence != null && !(value is string))
        {
            foreach (object item in sequence) FormatValue(item, prefix, dest);
            return;
        }
        dest.Append(prefix).AppendLine(value == null ? "（未实测）" : value.ToString());
    }

    async void Submit(string role, string line, Action<object> display)
    {
        if (busy) return;
        busy = true; controls.Enabled = false; run.Enabled = false;
        status.Text = "正在从本机登记库读取…";
        try
        {
            object value = await Task.Run(delegate { return process.Execute(paths, role, line); });
            if (!IsDisposed) display(value);
        }
        catch (Exception e) { if (!IsDisposed) status.Text = "未完成：" + e.Message; }
        finally
        {
            busy = false;
            if (!IsDisposed) { controls.Enabled = true; run.Enabled = true; }
        }
    }
}
}
