// 【职责】给玩家提供启动器内的画面设置，不要求编辑 XML 或输入参数。
// 【上下游】托盘或 --settings 直接打开；持久化交给 PlayerVideoChoices。
// 【不变量】默认沿用游戏，取消不会写入；只承诺下次启动对真实选项生效。
// 【复核】Windows 检查缩放、键盘导航、取消与保存后重启。
using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Globalization;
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
            {
                window.ShowDialog();
            }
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
    private readonly Dictionary<string, string> openedChoices;
    private readonly Dictionary<string, ComboBox> selectors = new Dictionary<string, ComboBox>();
    private const string Inherit = "沿用原设置 / 当前硬件档";

    internal PlayerSettingsWindow(string directory)
    {
        root = directory;
        Text = "疾风之刃 · 画面、帧率与声音";
        StartPosition = FormStartPosition.CenterScreen;
        AutoSize = true;
        AutoSizeMode = AutoSizeMode.GrowAndShrink;
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        MinimizeBox = false;
        var grid = new TableLayoutPanel { ColumnCount = 2, Padding = new Padding(12), AutoSize = true };
        var tabs = new TabControl { Width = 440, Height = 330 };
        var video = AddTab(tabs, "画面与帧率");
        var audio = AddTab(tabs, "声音");
        var controls = AddTab(tabs, "操作与快捷键");
        string audioNote;
        XmlElement options = ReadAudioOptions(root, out audioNote);
        openedChoices = PlayerVideoChoices.Read(root);
        AddPicturePresets(video);
        foreach (var field in PlayerVideoChoices.Fields)
        {
            var target = field.IsVolume ? audio : video;
            if (field.Key == PlayerVideoChoices.ShortcutKey)
            {
                target = controls;
            }
            bool enabled = !field.IsVolume || PlayerVideoChoices.VolumeNode(options, field.Key) != null;
            AddChoice(target, field, openedChoices, enabled);
        }
        var audioStatus = new Label { Text = audioNote, AutoSize = true, MaximumSize = new Size(400, 0) };
        audio.Controls.Add(audioStatus, 0, audio.RowCount++);
        audio.SetColumnSpan(audioStatus, 2);
        grid.Controls.Add(tabs, 0, grid.RowCount++);
        grid.SetColumnSpan(tabs, 2);
        var note = new Label { AutoSize = true };
        note.Text = "保存后下次启动生效；快捷键默认开启，仅游戏前台占用。";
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

    private void AddPicturePresets(TableLayoutPanel grid)
    {
        var buttons = new FlowLayoutPanel { AutoSize = true, WrapContents = false };
        var status = new Label { AutoSize = true, MaximumSize = new Size(380, 0) };
        status.Text = "画质预设只选画面项，不改帧率、音量和快捷键。";
        foreach (PicturePreset preset in PicturePreset.All)
        {
            var button = new Button { Text = preset.Label, AutoSize = true, MinimumSize = new Size(44, 0) };
            button.AutoSizeMode = AutoSizeMode.GrowAndShrink;
            button.AccessibleName = "画质预设：" + preset.Label;
            button.Click += (sender, args) => ChoosePicturePreset(preset, status);
            buttons.Controls.Add(button);
        }
        grid.Controls.Add(buttons, 0, grid.RowCount++);
        grid.SetColumnSpan(buttons, 2);
        grid.Controls.Add(status, 0, grid.RowCount++);
        grid.SetColumnSpan(status, 2);
    }

    private void ChoosePicturePreset(PicturePreset preset, Label status)
    {
        try
        {
            var values = preset.Read(root);
            foreach (var field in PlayerVideoChoices.Fields)
            {
                string value;
                if (values.TryGetValue(field.Key, out value))
                {
                    selectors[field.Key].SelectedIndex = Array.IndexOf(field.Values, value) + 1;
                }
            }
            status.Text = "已选择“" + preset.Label + "”，保存后下次启动生效。";
        }
        catch (IOException error)
        {
            status.Text = error.Message;
        }
        catch (UnauthorizedAccessException error)
        {
            status.Text = error.Message;
        }
        catch (FormatException error)
        {
            status.Text = error.Message;
        }
        catch (XmlException error)
        {
            status.Text = error.Message;
        }
    }

    private static TableLayoutPanel AddTab(TabControl tabs, string name)
    {
        var page = new TabPage(name) { AutoScroll = true };
        var grid = new TableLayoutPanel { ColumnCount = 2, AutoSize = true, Padding = new Padding(6) };
        page.Controls.Add(grid);
        tabs.TabPages.Add(page);
        return grid;
    }

    private static XmlElement ReadAudioOptions(string directory, out string note)
    {
        note = "仅读取现有音量项；灰色表示当前原文件没有此项。";
        string path = Path.Combine(directory, "option.xml");
        try
        {
            var doc = ProfileSettings.ReadOptionalXml(path, 4 * 1024 * 1024);
            if (doc == null || doc.DocumentElement == null)
            {
                return null;
            }
            return ProfileSettings.Child(doc.DocumentElement, "Option", false);
        }
        catch (IOException error)
        {
            note = "暂时无法读取声音配置：" + error.Message;
        }
        catch (UnauthorizedAccessException error)
        {
            note = "无权读取声音配置：" + error.Message;
        }
        catch (XmlException error)
        {
            note = "声音配置并非完整 XML：" + error.Message;
        }
        catch (FormatException error)
        {
            note = "无法识别声音配置：" + error.Message;
        }
        return null;
    }

    private void AddChoice(TableLayoutPanel grid, VideoChoice field,
                           IDictionary<string, string> values, bool enabled)
    {
        int row = grid.RowCount++;
        var name = new Label { Text = field.Label, AutoSize = true, Anchor = AnchorStyles.Left };
        var box = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList, Width = 184 };
        box.AccessibleName = field.Label;
        box.Items.Add(Inherit);
        if (field.Key == PlayerVideoChoices.ShortcutKey)
        {
            box.Items.AddRange(new string[] { "关闭", "开启" });
        }
        else if (field.IsVolume)
        {
            foreach (string value in field.Values)
            {
                decimal percent = decimal.Parse(value, CultureInfo.InvariantCulture) * 100m;
                box.Items.Add(percent.ToString("0", CultureInfo.InvariantCulture) + "%");
            }
        }
        else
        {
            box.Items.AddRange(field.Values);
        }
        box.Enabled = enabled;
        string stored;
        box.SelectedIndex = values.TryGetValue(field.Key, out stored)
            ? Array.IndexOf(field.Values, stored) + 1 : 0;
        selectors.Add(field.Key, box);
        grid.Controls.Add(name, 0, row);
        grid.Controls.Add(box, 1, row);
    }

    private void Save(object sender, EventArgs args)
    {
        var selected = new Dictionary<string, string>();
        foreach (var field in PlayerVideoChoices.Fields)
        {
            int index = selectors[field.Key].SelectedIndex;
            if (index > 0)
            {
                selected.Add(field.Key, field.Values[index - 1]);
            }
        }
        try
        {
            PlayerVideoChoices.SaveChanges(root, openedChoices, selected);
            DialogResult = DialogResult.OK;
            Close();
        }
        catch (IOException error) {
            MessageBox.Show(this, error.Message, "保存失败");
        }
        catch (UnauthorizedAccessException error) {
            MessageBox.Show(this, error.Message, "保存失败");
        }
        catch (FormatException error) {
            MessageBox.Show(this, error.Message, "保存失败：未覆盖原文件");
        }
        catch (XmlException error) {
            MessageBox.Show(this, error.Message, "保存失败：未覆盖原文件");
        }
    }
}
}
