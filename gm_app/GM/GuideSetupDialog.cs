// 【模块职责】让机主选择本机攻略所需的五个路径和独立校验摘要。
// 【上下游】输入来自自选文件，不访问管理接口；确认后返回本窗口使用的配置。
// 【线程模型与不变量】只在界面线程收集输入；取消不落盘，不替换实际配置。
// 【修改指南】浏览按钮不能写入或清空被选中的数据文件。
using System;
using System.Drawing;
using System.Windows.Forms;

namespace Kritika
{
internal sealed class GuideSetupDialog : Form
{
    readonly TextBox[] fields = new TextBox[6];
    internal GuidePaths Selected
        {
            get;
            private set;
        }

    internal GuideSetupDialog(GuidePaths current)
    {
        Text = "选择本机攻略文件";
        Font = new Font("Microsoft YaHei UI", 9);
        ClientSize = new Size(705, 345);
        MinimizeBox = false;
        MaximizeBox = false;
        FormBorderStyle = FormBorderStyle.FixedDialog;
        StartPosition = FormStartPosition.CenterParent;
        string[] labels = { "服务端 server.jar", "Java 依赖目录",      "build-book 攻略库",
                            "回执 index_sha256", "公式 Resource 目录", "我的攻略柜（新库亦可）" };
        string[] values = { current.ServerJar, current.Libraries, current.Catalog,
                            current.Expected,  current.Resource,  current.Shelf };
        for (int index = 0; index < labels.Length; index++)
        {
            AddField(index, labels[index], values[index]);
        }
        AddFooter();
    }

    void AddFooter()
    {
        var help = new Label {
            Left = 12, Top = 245, Width = 675, Height = 35,
            Text = "摘要从 build-book 的独立回执复制。攻略柜是你自己的 SQLite 文件，不要选择游戏数据库。"
        };
        var apply = new Button { Left = 475, Top = 293, Width = 100, Text = "使用本次配置" };
        var cancel = new Button { Left = 585, Top = 293, Width = 95, Text = "取消",
                                  DialogResult = DialogResult.Cancel };
        apply.Click += delegate
        {
            Apply();
        };
        Controls.Add(help);
        Controls.Add(apply);
        Controls.Add(cancel);
        AcceptButton = apply;
        CancelButton = cancel;
    }

    void AddField(int index, string label, string value)
    {
        int top = 14 + index * 37;
        Controls.Add(new Label { Left = 14, Top = top + 5, Width = 162, Text = label });
        var field =
            new TextBox { Left = 177, Top = top, Width = 416, Text = value, AccessibleName = label };
        fields[index] = field;
        Controls.Add(field);
        if (index == 3)
        {
            return;
        }
        var b = new Button { Left = 602, Top = top - 1, Width = 76, Text = "浏览…" };
        b.Click += delegate
        {
            Browse(index);
        };
        Controls.Add(b);
    }

    void Browse(int index)
    {
        if (index == 1 || index == 4)
        {
            using (var pick = new FolderBrowserDialog()) if (pick.ShowDialog(this) == DialogResult.OK)
            {
                fields[index].Text = pick.SelectedPath;
            }
            return;
        }
        FileDialog dialog;
        if (index == 5)
        {
            dialog = new SaveFileDialog { Filter = "我的攻略柜|*.sqlite", OverwritePrompt = true };
        }
        else
        {
            dialog = new OpenFileDialog { CheckFileExists = true };
        }
        using (dialog) if (dialog.ShowDialog(this) == DialogResult.OK)
        {
            fields[index].Text = dialog.FileName;
        }
    }

    void Apply()
    {
        var value = new GuidePaths { ServerJar = fields[0].Text.Trim(), Libraries = fields[1].Text.Trim(),
                                     Catalog = fields[2].Text.Trim(),   Expected = fields[3].Text.Trim(),
                                     Resource = fields[4].Text.Trim(),  Shelf = fields[5].Text.Trim() };
        try
        {
            value.Validate();
            Selected = value;
            DialogResult = DialogResult.OK;
            Close();
        }
        catch (Exception error)
        {
            MessageBox.Show(this, error.Message, Text);
        }
    }
}
}
