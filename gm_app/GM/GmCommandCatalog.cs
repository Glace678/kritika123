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
        RunQuickGm(form, label, false);
    }

    void RunQuickGm(string form, string label, bool preConfirmed)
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

        Dictionary<string, string> fields = GmCommandGuard.ParseForm(form);
        string action = GmCommandGuard.ReadField(fields, "action");
        string validationError;
        if (!GmCommandGuard.ValidateRequiredFields(action, fields, out validationError))
        {
            info.Text = label + " 已拦截：" + validationError;
            return;
        }

        long remainingMs;
        if (GmCommandGuard.IsInCooldown(GmCommandGuard.NowUtcMs(), out remainingMs))
        {
            info.Text = label + " 已拦截：写指令冷却中，请 " +
                        remainingMs.ToString(System.Globalization.CultureInfo.InvariantCulture) + " ms 后重试";
            return;
        }

        if (!preConfirmed && !ConfirmGmAction(this, action, label, fields))
        {
            info.Text = label + " 已取消（未通过二次强确认）";
            return;
        }

        if (!GmCommandGuard.TryAcquireCooldown(GmCommandGuard.NowUtcMs(), out remainingMs))
        {
            info.Text = label + " 已拦截：写指令冷却中，请 " +
                        remainingMs.ToString(System.Globalization.CultureInfo.InvariantCulture) + " ms 后重试";
            return;
        }

        DispatchQuickGm(id, connection, form, label);
    }

    void DispatchQuickGm(int id, Connection connection, string form, string label)
    {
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

internal static partial class GmCommandGuard
{
    internal const long CooldownWindowMs = 1500L;
    private static readonly long UnixEpochTicks =
        new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc).Ticks;
    internal static readonly string[] AllWriteActions = {
        "edit_character", "send_mail", "recall_mail", "rates",    "kick",
        "mute",           "ban",       "unban",       "broadcast", "backup", "rollback"
    };
    private static long lastDispatchUtcMs = long.MinValue;

    internal static bool IsKnownWriteAction(string action)
    {
        if (string.IsNullOrEmpty(action))
        {
            return false;
        }

        string trimmed = action.Trim();
        for (int i = 0; i < AllWriteActions.Length; i++)
        {
            if (string.Equals(AllWriteActions[i], trimmed, StringComparison.Ordinal))
            {
                return true;
            }
        }
        return false;
    }

    internal static string ExpectedToken(string action, string target)
    {
        string act = (action ?? "").Trim();
        string tgt = (target ?? "").Trim();
        switch (act)
        {
        case "edit_character":
        case "recall_mail":
        case "kick":
        case "mute":
        case "ban":
        case "unban":
            return tgt;
        case "send_mail":
            return tgt == "0" ? "CONFIRM-ALL-MAIL" : tgt;
        case "broadcast":
            return "CONFIRM-BROADCAST";
        case "rates":
            return "CONFIRM-RATES";
        case "backup":
            return "CONFIRM-BACKUP";
        case "rollback":
            return "CONFIRM-ROLLBACK";
        default:
            return "";
        }
    }

    internal static bool EvaluateConfirmation(string action, string target, string userInput)
    {
        string expected = ExpectedToken(action, target);
        if (string.IsNullOrEmpty(expected) || string.IsNullOrEmpty(userInput))
        {
            return false;
        }

        return string.Equals(userInput.Trim(), expected, StringComparison.Ordinal);
    }

    internal static long NowUtcMs()
    {
        return (DateTime.UtcNow.Ticks - UnixEpochTicks) / TimeSpan.TicksPerMillisecond;
    }

    internal static bool IsInCooldown(long nowUtcMs, out long remainingMs)
    {
        long last = Interlocked.Read(ref lastDispatchUtcMs);
        if (last == long.MinValue || nowUtcMs - last >= CooldownWindowMs)
        {
            remainingMs = 0L;
            return false;
        }

        long elapsed = nowUtcMs - last;
        remainingMs = elapsed < 0L ? CooldownWindowMs : (CooldownWindowMs - elapsed);
        return true;
    }

    internal static bool TryAcquireCooldown(long nowUtcMs)
    {
        long ignored;
        return TryAcquireCooldown(nowUtcMs, out ignored);
    }

    internal static bool TryAcquireCooldown(long nowUtcMs, out long remainingMs)
    {
        while (true)
        {
            long last = Interlocked.Read(ref lastDispatchUtcMs);
            if (last != long.MinValue && nowUtcMs - last < CooldownWindowMs)
            {
                long elapsed = nowUtcMs - last;
                remainingMs = elapsed < 0L ? CooldownWindowMs : (CooldownWindowMs - elapsed);
                return false;
            }

            if (Interlocked.CompareExchange(ref lastDispatchUtcMs, nowUtcMs, last) == last)
            {
                remainingMs = 0L;
                return true;
            }
        }
    }

    internal static void ResetCooldown()
    {
        Interlocked.Exchange(ref lastDispatchUtcMs, long.MinValue);
    }

    internal static Dictionary<string, string> ParseForm(string form)
    {
        var result = new Dictionary<string, string>(StringComparer.Ordinal);
        if (string.IsNullOrEmpty(form))
        {
            return result;
        }

        string[] pairs = form.Split('&');
        for (int i = 0; i < pairs.Length; i++)
        {
            string pair = pairs[i];
            if (string.IsNullOrEmpty(pair))
            {
                continue;
            }

            int eq = pair.IndexOf('=');
            string key = eq >= 0 ? UnescapeFormPart(pair.Substring(0, eq)) : UnescapeFormPart(pair);
            string val = eq >= 0 ? UnescapeFormPart(pair.Substring(eq + 1)) : "";
            result[key] = val;
        }
        return result;
    }

    internal static string ReadField(Dictionary<string, string> fields, string key)
    {
        string value;
        if (fields != null && fields.TryGetValue(key, out value) && value != null)
        {
            return value.Trim();
        }
        return "";
    }

    private static string UnescapeFormPart(string raw)
    {
        string spaced = (raw ?? "").Replace('+', ' ');
        try
        {
            return Uri.UnescapeDataString(spaced);
        }
        catch (UriFormatException)
        {
            return spaced;
        }
    }

    internal static string BuildSummary(string action, string label, Dictionary<string, string> fields)
    {
        string act = (action ?? "").Trim();
        string target = ExtractTarget(act, fields);
        string expected = ExpectedToken(act, target);
        string targetDisplay = FormatTargetDisplay(act, target);
        var sb = new StringBuilder();
        sb.AppendLine("操作类型：" + (string.IsNullOrEmpty(label) ? act : label) + " (" + act + ")");
        sb.AppendLine("影响目标：" + targetDisplay);
        sb.AppendLine("校验口令：" + expected);
        sb.Append("关键参数：");
        AppendParamPreview(sb, fields);
        return sb.ToString();
    }

    private static string FormatTargetDisplay(string act, string target)
    {
        if (act == "send_mail" && target == "0")
        {
            return "全服发放（owner=0，高危影响所有玩家）";
        }

        if (act == "backup" || act == "broadcast" || act == "rates" || act == "rollback")
        {
            return string.IsNullOrEmpty(target) ? "全局 / 系统级" : "全局 / 系统级（" + target + "）";
        }

        return string.IsNullOrEmpty(target) ? "（未指定）" : target;
    }

    private static void AppendParamPreview(StringBuilder sb, Dictionary<string, string> fields)
    {
        if (fields == null || fields.Count == 0)
        {
            sb.Append("（无附加参数）");
            return;
        }

        int count = 0;
        foreach (var entry in fields)
        {
            if (entry.Key == "action")
            {
                continue;
            }

            if (count > 0)
            {
                sb.Append("；");
            }
            string val = entry.Value ?? "";
            if (val.Length > 48)
            {
                val = val.Substring(0, 48) + "...";
            }
            sb.Append(entry.Key).Append("=").Append(val);
            count++;
        }

        if (count == 0)
        {
            sb.Append("（无附加参数）");
        }
    }
}
}
