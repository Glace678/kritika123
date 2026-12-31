// 【模块职责】授权 GM 操作与选择。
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
    internal static bool ShouldBlockWrite(Connection connection, out string reason)
    {
        reason = null;
        if (connection == null)
        {
            return true;
        }
        if (connection.ClientReadOnlyLock)
        {
            reason = "当前处于客户端只读安全锁，请先解锁后再执行写操作";
            return true;
        }
        return !connection.CanWrite;
    }

    void RunQuickGm(string form, string label)
    {
        int id = generation;
        var connection = active;
        string blockReason;
        if (ShouldBlockWrite(connection, out blockReason))
        {
            if (blockReason != null)
            {
                info.Text = blockReason;
            }
            return;
        }

        gmBtn.Enabled = backupBtn.Enabled = false;
        info.Text = "正在执行 " + label + "…";
        ThreadPool.QueueUserWorkItem(delegate {
            try
            {
                Json res = connection.Call("gm", form);
                Post(id, delegate {
                    SyncWriteButtons();
                    ReadView(null);
                    info.Text = label + " 已完成 · 审计 #" +
                                (res.ContainsKey("auditId") ? Convert.ToString(res["auditId"]) : "OK");
                });
            }
            catch (Exception error)
            {
                string msg = Error(error);
                Post(id, delegate {
                    SyncWriteButtons();
                    info.Text = label + " 失败：" + msg;
                });
            }
        });
    }
    void OpenGmDialog()
    {
        var connection = active;
        string blockReason;
        if (ShouldBlockWrite(connection, out blockReason))
        {
            if (blockReason != null)
            {
                info.Text = blockReason;
            }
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
        return ResolveDefaultGmOperation(selected, role);
    }

    internal static int ResolveDefaultGmOperation(int tabIndex, string role)
    {
        int defaultIndex = 0;
        if (tabIndex == 4)
        {
            defaultIndex = 3;
        }
        else if (tabIndex == 1)
        {
            defaultIndex = 4;
        }
        else if (tabIndex == 9)
        {
            defaultIndex = 6;
        }
        else if (tabIndex == 5)
        {
            defaultIndex = 8;
        }
        else if (tabIndex == 6 && role == "SUPER_ADMIN")
        {
            defaultIndex = 9;
        }
        else if (tabIndex == 7 && role == "SUPER_ADMIN")
        {
            defaultIndex = 10;
        }

        return defaultIndex;
    }

    sealed class GmSelection
    {
        public string Id, Owner, Key, Value, RollbackToken, Level, Gold;
    }
}
}
