// 【模块职责】让机主在双仓原生窗口中浏览职业攻略、分享与五维导师。
// 【上下游】按钮与键盘命令走同一个本地 Java 命令接口；返回真实登记库的结果。
// 【线程模型与不变量】界面线程只展示；一个窗口同时只运行一个命令，关闭时回收子进程。
// 【修改指南】明确区分假设面板与实战伤害，保留无登录入口和错误提示。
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
    readonly TextBox result = new TextBox {
        AccessibleName = "GuideResult", Dock = DockStyle.Fill, ReadOnly = true, Multiline = true,
        ScrollBars = ScrollBars.Both,   WordWrap = false
    };
    readonly Label status =
        new Label { AccessibleName = "GuideStatus", Dock = DockStyle.Bottom, AutoSize = false,
                    Height = 28, Text = "选择本机文件，然后读取职业。" };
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
        var tip = new Label {
            Dock = DockStyle.Top, Height = 50, Padding = new Padding(8),
            Text = "本机职业攻略 · 原表参考，不代表推荐最优。导师使用明示的假设面板，不读取角色账号。"
        };
        BuildToolbar();
        var input = CreateCommandBar();
        Controls.Add(result);
        Controls.Add(input);
        Controls.Add(status);
        Controls.Add(controls);
        Controls.Add(tip);
        roles.SelectedIndexChanged += delegate
        {
            skills.Items.Clear();
        };
        FormClosed += delegate
        {
            process.Dispose();
        };
        AcceptButton = run;
        paths = new GuidePaths();
        if (!String.IsNullOrWhiteSpace(config))
        {
            LoadConfig(config);
        }
    }

    void BuildToolbar()
    {
        controls.Dock = DockStyle.Top;
        controls.Height = 150;
        controls.Padding = new Padding(6);
        Add("选择文件", "GuideSetup", Setup);
        Add("读取职业", "GuideConnect", ReadRoles);
        controls.Controls.Add(roles);
        Add("参考卡", "GuideShow", () => Send("/build show stock"));
        Add("我的攻略", "GuideList", () => Send("/build list"));
        Add("导出当前", "GuideExport", () => Send("/build export"));
        Add("导入分享", "GuideImport", () => PromptCommand("粘贴 KRB1 分享码", "/build import "));
        Add("置顶攻略", "GuidePin", () => PromptCommand("输入“我的攻略”中的 id", "/build pin "));
        Add("70级技能", "GuideDiscover", ReadSkills);
        controls.Controls.Add(skills);
        Add("示例导师", "GuideCoach", Coach);
    }

    FlowLayoutPanel CreateCommandBar()
    {
        var input =
            new FlowLayoutPanel { Dock = DockStyle.Bottom, Height = 42, Padding = new Padding(4) };
        input.Controls.Add(command);
        run.AccessibleName = "GuideRun";
        run.Text = "执行命令";
        run.AutoSize = true;
        run.Click += delegate
        {
            Send(command.Text.Trim());
        };
        input.Controls.Add(run);
        return input;
    }

    static ComboBox Choice(string name, int width)
    {
        return new ComboBox { AccessibleName = name, Width = width,
                              DropDownStyle = ComboBoxStyle.DropDownList };
    }

    void Add(string label, string name, Action action)
    {
        var b = new Button { Text = label, AccessibleName = name, AutoSize = true };
        b.Click += delegate
        {
            action();
        };
        controls.Controls.Add(b);
    }

    void LoadConfig(string config)
    {
        try
        {
            paths = GuidePaths.Load(config);
            paths.Validate();
            status.Text = "本机配置已就绪，可读取职业。";
        }
        catch (Exception e)
        {
            status.Text = e.Message;
        }
    }

    void Setup()
    {
        using (var form = new GuideSetupDialog(paths))
        {
            if (form.ShowDialog(this) != DialogResult.OK)
            {
                return;
            }
            paths = form.Selected;
            roles.Items.Clear();
            skills.Items.Clear();
            result.Clear();
            status.Text = "本机文件已选择。按「读取职业」打开登记库。";
        }
    }

    void ReadRoles()
    {
        Submit(null, null, delegate(object value) {
            Fill(roles, value);
            status.Text = roles.Items.Count + " 个原表职业";
        });
    }

    void ReadSkills()
    {
        string role = Selected(roles);
        if (role == null)
        {
            status.Text = "请先读取并选择职业。";
            return;
        }
        Submit(role, "/coach skills 70", delegate(object value) {
            Fill(skills, value);
            status.Text = "该职业 70 级可诊断的单段技能：" + skills.Items.Count;
        });
    }

    static void Fill(ComboBox box, object value)
    {
        box.Items.Clear();
        foreach (object entry in (IEnumerable)value)
        {
            box.Items.Add(entry);
        }
        if (box.Items.Count != 0)
        {
            box.SelectedIndex = 0;
        }
    }

    static string Selected(ComboBox box)
    {
        return box.SelectedItem as string;
    }

    void PromptCommand(string title, string prefix)
    {
        if (Selected(roles) == null)
        {
            status.Text = "请先选择职业。";
            return;
        }
        using (var dialog = new Form())
        {
            dialog.Text = title;
            dialog.StartPosition = FormStartPosition.CenterParent;
            dialog.ClientSize = new Size(520, 105);
            dialog.Font = Font;
            var text = new TextBox { Left = 12, Top = 16, Width = 490, MaxLength = 24400,
                                     AccessibleName = "GuideArgument" };
            var ok = new Button { Left = 315, Top = 55, Width = 85, Text = "确定",
                                  DialogResult = DialogResult.OK };
            var cancel =
                new Button { Left = 414, Top = 55, Text = "取消", DialogResult = DialogResult.Cancel };
            dialog.Controls.AddRange(new Control[] { text, ok, cancel });
            dialog.AcceptButton = ok;
            dialog.CancelButton = cancel;
            if (dialog.ShowDialog(this) != DialogResult.OK)
            {
                return;
            }
            command.Text = prefix + text.Text.Trim();
        }
        Send(command.Text);
    }

    void Coach()
    {
        string skill = Selected(skills);
        if (skill == null)
        {
            status.Text = "先读取当前职业 70 级可诊断的技能。";
            return;
        }
        command.Text = "/coach " + skill + " 1 70 70 1000 0.2 1.5 15 500 8";
        Send(command.Text);
    }

    void Send(string line)
    {
        string role = Selected(roles);
        if (role == null)
        {
            status.Text = "先读取并选择职业。";
            return;
        }
        Submit(role, line, delegate(object value) {
            var output = new StringBuilder();
            WriteCoachSummary(value, output);
            FormatValue(value, "", output);
            result.Text = output.ToString().TrimEnd();
            status.Text = "完成 · " + role;
        });
    }

    static void WriteCoachSummary(object value, StringBuilder output)
    {
        var data = value as IDictionary;
        if (data == null || !Object.Equals(data["source"], "explicit_nonplayer_scenario"))
        {
            return;
        }
        output.Append("本机导师 · 自填 PvE 面板　技能：").AppendLine(Convert.ToString(data["skill_id"]));
        output.Append("单次命中期望 ").Append(Measure(data["expected_single_hit"]));
        output.Append("　原表冷却 ").Append(Measure(data["ordinary_cooldown_seconds"])).AppendLine(" 秒");
        output.Append("仅按冷却换算 ").Append(Measure(data["cooldown_only_dps"])).AppendLine(" / 秒");
        output.AppendLine("以下分别只改一个词条；不是原版实战 DPS，也不代表实际连段。");
        var margins = (IDictionary)data["marginals"];
        AddMargin(output, margins, "attack", "攻击力 +1");
        AddMargin(output, margins, "crit", "暴击加成 +1 个百分点");
        AddMargin(output, margins, "crit_damage", "暴击倍率 +0.01");
        AddMargin(output, margins, "element", "原表第一有效元素等级 +1");
        AddMargin(output, margins, "cooldown", "假设冷却缩减 +1 个百分点");
        output.AppendLine();
        output.AppendLine("摘要显示至三位小数；以下保留完整计算字段：");
    }

    static string Measure(object value)
    {
        if (value == null)
        {
            return "未测";
        }
        var culture = System.Globalization.CultureInfo.InvariantCulture;
        return Convert.ToDouble(value, culture).ToString("0.###", culture);
    }

    static void AddMargin(StringBuilder output, IDictionary margins, string key, string label)
    {
        var metric = (IDictionary)margins[key];
        output.Append(label).Append("：单次差值 ").Append(Measure(metric["expected_damage_difference"]));
        output.Append("　冷却折算差值 ").Append(Measure(metric["cooldown_only_dps_difference"]));
        output.AppendLine(" / 秒");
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
            foreach (object item in sequence)
            {
                FormatValue(item, prefix, dest);
            }
            return;
        }
        dest.Append(prefix).AppendLine(value == null ? "（未实测）" : value.ToString());
    }

    async void Submit(string role, string line, Action<object> display)
    {
        if (busy)
        {
            return;
        }
        busy = true;
        controls.Enabled = false;
        run.Enabled = false;
        status.Text = "正在从本机登记库读取…";
        try
        {
            object value = await Task.Run(() => process.Execute(paths, role, line));
            if (!IsDisposed)
            {
                display(value);
            }
        }
        catch (Exception e)
        {
            if (!IsDisposed)
            {
                status.Text = "未完成：" + e.Message;
            }
        }
        finally
        {
            busy = false;
            if (!IsDisposed)
            {
                controls.Enabled = true;
                run.Enabled = true;
            }
        }
    }
}
}
