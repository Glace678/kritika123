// 【职责】给玩家提供启动器内的画面设置，不要求编辑 XML 或输入参数。
// 【上下游】托盘或 --settings 直接打开；持久化交给 PlayerVideoChoices。
// 【不变量】默认沿用游戏，取消不会写入；只承诺下次启动对真实选项生效。
// 【复核】Windows 检查缩放、键盘导航、取消与保存后重启。
using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Windows.Forms;
using System.Xml;
namespace KritikaOfflineLauncher
{
internal static partial class Program
{
    internal static void WritePlayerChoiceXml(string path, XmlDocument doc)
    {
        WriteUtf16LeXml(path, doc);
    }

    private static void OpenPlayerSettings(string root)
    {
        try
        {
            using (var window = new PlayerSettingsWindow(root))
                window.ShowDialog();
        }
        catch (IOException error) {
            ShowError("无法读取画面设置：" + error.Message);
        }
        catch (UnauthorizedAccessException error) {
            ShowError("无权访问画面设置：" + error.Message);
        }
        catch (FormatException error) {
            ShowError(error.Message);
        }
        catch (XmlException error) {
            ShowError("设置 XML 损坏：" + error.Message);
        }
    }
}

internal sealed class PlayerSettingsWindow : Form
{
    private readonly string root;
    private readonly Dictionary<string, ComboBox> selectors = new Dictionary<string, ComboBox>();
    private const string Inherit = "沿用原设置 / 当前硬件档";

    internal PlayerSettingsWindow(string directory)
    {
        root = directory;
        Text = "疾风之刃 · 画面与帧率";
        StartPosition = FormStartPosition.CenterScreen;
        AutoSize = true;
        AutoSizeMode = AutoSizeMode.GrowAndShrink;
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        MinimizeBox = false;
        var grid = new TableLayoutPanel { ColumnCount = 2, Padding = new Padding(12), AutoSize = true };
        var values = PlayerVideoChoices.Read(root);
        foreach (var field in PlayerVideoChoices.Fields)
        {
            AddChoice(grid, field, values);
        }
        var note = new Label { Text = "下次启动生效。0/1 表示关闭/开启；数值档沿用原版定义。", AutoSize = true };
        grid.Controls.Add(note, 0, grid.RowCount++);
        grid.SetColumnSpan(note, 2);
        var save = new Button { Text = "保存", AutoSize = true };
        var cancel = new Button { Text = "取消", AutoSize = true, DialogResult = DialogResult.Cancel };
        save.Click += Save;
        cancel.Click += delegate
        {
            Close();
        };
        int row = grid.RowCount++;
        grid.Controls.Add(save, 0, row);
        grid.Controls.Add(cancel, 1, row);
        AcceptButton = save;
        CancelButton = cancel;
        Controls.Add(grid);
    }

    private void AddChoice(TableLayoutPanel grid, VideoChoice field, IDictionary<string, string> values)
    {
        int row = grid.RowCount++;
        var name = new Label { Text = field.Label, AutoSize = true, Anchor = AnchorStyles.Left };
        var box = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList, Width = 184 };
        box.Items.Add(Inherit);
        box.Items.AddRange(field.Values);
        string stored;
        box.SelectedItem = values.TryGetValue(field.Key, out stored) ? stored : Inherit;
        selectors.Add(field.Key, box);
        grid.Controls.Add(name, 0, row);
        grid.Controls.Add(box, 1, row);
    }

    private void Save(object sender, EventArgs args)
    {
        var selected = new Dictionary<string, string>();
        foreach (var choice in selectors)
        {
            if (choice.Value.SelectedIndex > 0)
            {
                selected.Add(choice.Key, (string)choice.Value.SelectedItem);
            }
        }
        try
        {
            PlayerVideoChoices.Write(root, selected);
            DialogResult = DialogResult.OK;
            Close();
        }
        catch (IOException error) {
            MessageBox.Show(this, error.Message, "保存失败");
        }
        catch (UnauthorizedAccessException error) {
            MessageBox.Show(this, error.Message, "保存失败");
        }
    }
}
}
