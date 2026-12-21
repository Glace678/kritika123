// 【模块职责】隔离练习与工作表。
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
}
}
