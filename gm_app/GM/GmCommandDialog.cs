// 【模块职责】GM 操作对话框与参数编码。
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
            var go = new Button();
            Style(go, "立即执行");
            go.ForeColor = Mint;
            var cancel = new Button { DialogResult = DialogResult.Cancel };
            Style(cancel, "取消");
            var inputs = new Dictionary<string, Control>();
            string confirmedForm = null;
            string confirmedLabel = null;
            Action rebuild = CreateFieldRebuilder(operations, pick, selectedValues, fields, inputs);
            pick.SelectedIndexChanged += delegate
            {
                rebuild();
            };
            go.Click += delegate
            {
                string action = operations[pick.SelectedIndex];
                string label = names[pick.SelectedIndex];
                string form = EncodeGmForm(action, inputs);
                if (TryConfirmDialogSubmission(dialog, action, label, form))
                {
                    confirmedForm = form;
                    confirmedLabel = label;
                    dialog.DialogResult = DialogResult.OK;
                    dialog.Close();
                }
            };
            root.Controls.AddRange(new Control[] { pick, fields, go, cancel });
            dialog.Controls.Add(root);
            rebuild();
            if (dialog.ShowDialog(this) != DialogResult.OK || string.IsNullOrEmpty(confirmedForm))
            {
                return;
            }

            RunQuickGm(confirmedForm, confirmedLabel, true);
        }
    }

    static Action CreateFieldRebuilder(List<string> operations, ComboBox pick, GmSelection selectedValues,
        FlowLayoutPanel fields, Dictionary<string, Control> inputs)
    {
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
        return delegate
        {
            fields.Controls.Clear();
            inputs.Clear();
            PopulateGmFields(operations[pick.SelectedIndex], selectedValues, fields, inputs, addBox, addDrop);
        };
    }

    bool TryConfirmDialogSubmission(Form dialog, string action, string label, string form)
    {
        Dictionary<string, string> parsedFields = GmCommandGuard.ParseForm(form);
        string validationError;
        if (!GmCommandGuard.ValidateRequiredFields(action, parsedFields, out validationError))
        {
            MessageBox.Show(dialog, validationError, "参数校验未通过", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return false;
        }

        return ConfirmGmAction(dialog, action, label, parsedFields);
    }

    bool ConfirmGmAction(IWin32Window owner, string action, string label, Dictionary<string, string> fields)
    {
        string target = GmCommandGuard.ExtractTarget(action, fields);
        string expected = GmCommandGuard.ExpectedToken(action, target);
        if (string.IsNullOrEmpty(expected))
        {
            return false;
        }

        using (var confirmDialog = new Form())
        {
            ConfigureConfirmDialog(confirmDialog, label);
            var summaryBox = CreateConfirmSummaryBox(GmCommandGuard.BuildSummary(action, label, fields));
            var promptLabel = new Label
            {
                Width = 510,
                Height = 36,
                ForeColor = Amber,
                Margin = new Padding(0, 8, 0, 4),
                Text = "请手动输入确认口令/目标以解锁执行（禁止粘贴）：" + expected
            };
            var tokenBox = CreateConfirmInputBox();
            var confirmBtn = new Button { Enabled = false };
            Style(confirmBtn, "确认执行");
            confirmBtn.ForeColor = Amber;
            var cancelBtn = new Button { DialogResult = DialogResult.Cancel };
            Style(cancelBtn, "取消");
            tokenBox.TextChanged += delegate
            {
                confirmBtn.Enabled = GmCommandGuard.EvaluateConfirmation(action, target, tokenBox.Text);
            };
            confirmBtn.Click += delegate
            {
                if (GmCommandGuard.EvaluateConfirmation(action, target, tokenBox.Text))
                {
                    confirmDialog.DialogResult = DialogResult.OK;
                    confirmDialog.Close();
                }
            };
            var layout = new FlowLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(16) };
            layout.Controls.AddRange(new Control[] { summaryBox, promptLabel, tokenBox, confirmBtn, cancelBtn });
            confirmDialog.Controls.Add(layout);
            confirmDialog.CancelButton = cancelBtn;
            return confirmDialog.ShowDialog(owner) == DialogResult.OK;
        }
    }

    void ConfigureConfirmDialog(Form confirmDialog, string label)
    {
        confirmDialog.Text = "高危 GM 指令二次强确认 · " + label;
        confirmDialog.Size = new Size(560, 360);
        confirmDialog.BackColor = Night;
        confirmDialog.ForeColor = Mint;
        confirmDialog.Font = Font;
        confirmDialog.StartPosition = FormStartPosition.CenterParent;
        confirmDialog.FormBorderStyle = FormBorderStyle.FixedDialog;
        confirmDialog.MaximizeBox = false;
        confirmDialog.MinimizeBox = false;
    }

    static TextBox CreateConfirmSummaryBox(string summary)
    {
        return new TextBox
        {
            Multiline = true,
            ReadOnly = true,
            ScrollBars = ScrollBars.Vertical,
            Width = 510,
            Height = 148,
            BackColor = Slate,
            ForeColor = Color.WhiteSmoke,
            BorderStyle = BorderStyle.FixedSingle,
            Text = summary
        };
    }

    static TextBox CreateConfirmInputBox()
    {
        var tokenBox = new TextBox { ShortcutsEnabled = false };
        StyleInput(tokenBox, 510, "");
        tokenBox.ContextMenu = new ContextMenu();
        tokenBox.KeyDown += (sender, eventArgs) =>
        {
            bool isPaste = (eventArgs.Control && eventArgs.KeyCode == System.Windows.Forms.Keys.V) ||
                           (eventArgs.Shift && eventArgs.KeyCode == System.Windows.Forms.Keys.Insert);
            if (isPaste)
            {
                eventArgs.SuppressKeyPress = true;
                eventArgs.Handled = true;
            }
        };
        return tokenBox;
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
            addBox("owner", "角色 ID(0=全服)", string.IsNullOrEmpty(selection.Id) ? "" : selection.Id);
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
}

internal static partial class GmCommandGuard
{
    internal static string ExtractTarget(string action, Dictionary<string, string> fields)
    {
        string act = (action ?? "").Trim();
        switch (act)
        {
        case "edit_character":
        case "mute":
            return ReadField(fields, "id");
        case "send_mail":
            return ReadField(fields, "owner");
        case "recall_mail":
            return ReadField(fields, "mail_id");
        case "kick":
        case "ban":
            return ReadField(fields, "target_value");
        case "unban":
            return ReadField(fields, "ban_id");
        case "rates":
            return ReadField(fields, "key");
        case "broadcast":
            return ReadField(fields, "message");
        case "rollback":
            return ReadField(fields, "token");
        default:
            return "";
        }
    }

    internal static bool ValidateRequiredFields(string action, Dictionary<string, string> fields,
        out string errorMessage)
    {
        string act = (action ?? "").Trim();
        if (!IsKnownWriteAction(act))
        {
            errorMessage = "未识别的 GM 写指令：" + act;
            return false;
        }

        if (act == "backup")
        {
            errorMessage = "";
            return true;
        }

        if (act == "rates")
        {
            return RequireNonEmpty(fields, "key", "配置项", out errorMessage) &&
                   RequireNonEmpty(fields, "value", "新数值", out errorMessage);
        }

        return ValidateSingleTargetField(act, fields, out errorMessage);
    }

    private static bool ValidateSingleTargetField(string act, Dictionary<string, string> fields,
        out string errorMessage)
    {
        switch (act)
        {
        case "edit_character":
        case "mute":
            return RequireNonEmpty(fields, "id", "角色 ID", out errorMessage);
        case "send_mail":
            return RequireNonEmpty(fields, "owner", "目标角色 ID（全服请显式填写 0）", out errorMessage);
        case "recall_mail":
            return RequireNonEmpty(fields, "mail_id", "邮件 ID", out errorMessage);
        case "kick":
        case "ban":
            return RequireNonEmpty(fields, "target_value", "目标标识", out errorMessage);
        case "unban":
            return RequireNonEmpty(fields, "ban_id", "封禁记录 ID", out errorMessage);
        case "broadcast":
            return RequireNonEmpty(fields, "message", "全服公告内容", out errorMessage);
        case "rollback":
            return RequireNonEmpty(fields, "token", "回滚令牌", out errorMessage);
        default:
            errorMessage = "未识别的 GM 写指令：" + act;
            return false;
        }
    }

    private static bool RequireNonEmpty(Dictionary<string, string> fields, string key, string fieldTitle,
        out string errorMessage)
    {
        if (string.IsNullOrEmpty(ReadField(fields, key)))
        {
            errorMessage = fieldTitle + "不能为空，请显式填写后再执行。";
            return false;
        }

        errorMessage = "";
        return true;
    }
}
}
