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
}
}
