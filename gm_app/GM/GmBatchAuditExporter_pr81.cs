// 【模块职责】提供 11 条 GM 指令强类型 Schema 校验、角色权限复核、注入拦截与批量审计导出。
// 【上下游】被 GmBookmarks 批量预演入口与 L152 回归套件调用，输出结构化校验结果与审计 JSON。
// 【不变量】纯内存无网络与磁盘副作用；严格遵循原版数值上限；零第三方依赖并兼容 C# 5 / .NET 4.0+。
// 【复核】在 Linux .NET 10 与 C# 5 严格零告警模式下运行 L152_CommandValidatorFuzzTest 全量验证。
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Net;
using System.Text;

namespace Kritika
{
internal sealed class GmCommandValidationResult
{
    public readonly bool IsValid;
    public readonly string CommandId, OperatorRole, ErrorCode, FieldName, ErrorMessage, NormalizedForm;

    private GmCommandValidationResult(bool isValid, string cmd, string role, string code, string field, string msg, string form)
    {
        IsValid = isValid;
        CommandId = cmd ?? string.Empty;
        OperatorRole = role ?? string.Empty;
        ErrorCode = code ?? string.Empty;
        FieldName = field ?? string.Empty;
        ErrorMessage = msg ?? string.Empty;
        NormalizedForm = form ?? string.Empty;
    }

    internal static GmCommandValidationResult Pass(string cmd, string role, string form)
    {
        return new GmCommandValidationResult(true, cmd, role, string.Empty, string.Empty, string.Empty, form);
    }

    internal static GmCommandValidationResult Fail(string cmd, string role, string code, string field, string msg)
    {
        return new GmCommandValidationResult(false, cmd, role, code, field, msg, string.Empty);
    }
}

internal sealed class GmBatchCommandRequest
{
    public readonly string CommandId;
    public readonly IDictionary<string, string> Parameters;
    internal GmBatchCommandRequest(string commandId, IDictionary<string, string> parameters)
    {
        CommandId = commandId;
        Parameters = parameters;
    }
}

internal sealed class GmBatchPreviewReport
{
    public readonly string OperatorRole;
    public readonly int TotalCount, AcceptedCount, RejectedCount;
    public readonly IList<GmCommandValidationResult> Results;
    public bool AllPassed { get { return RejectedCount == 0; } }

    internal GmBatchPreviewReport(string role, List<GmCommandValidationResult> results, int accepted, int rejected)
    {
        OperatorRole = role ?? string.Empty;
        Results = results.AsReadOnly();
        TotalCount = results.Count;
        AcceptedCount = accepted;
        RejectedCount = rejected;
    }
}

internal static partial class GmBatchAuditExporter
{
    internal const string RoleSuperAdmin = "SUPER_ADMIN";
    internal const string RoleGmOperator = "GM_OPERATOR";
    internal const long MinLevel = 1L, MaxLevel = 70L, MinItemQuantity = 1L, MaxItemQuantity = 99L;
    internal const long MaxCurrency = 999999999999L, MaxVipStep = 20L;
    internal const decimal MinRate = 0.1m, MaxRate = 10.0m;
    internal const long MaxMuteMinutes = 43200L, MaxMuteSeconds = 2592000L;
    internal const long MaxBanMinutes = 525600L, MaxBanSeconds = 31536000L;
    internal const int MaxSnapshotIdLength = 64, MaxTitleLength = 80, MaxReasonLength = 200;
    internal const int MaxBroadcastLength = 300, MaxBodyLength = 500;

    private static readonly HashSet<string> SuperAdminOnly = SetOf("backup", "rollback");
    private static readonly HashSet<string> AllowedRateKeys = SetOf(
        "experience", "gold", "drop", "enhance", "raid", "water", "fishing",
        "fatigue", "enforce", "observe", "correct", "quarantine", "suspend");

    private static readonly Dictionary<string, HashSet<string>> AllowedFields =
        new Dictionary<string, HashSet<string>>(StringComparer.Ordinal)
    {
        { "edit_character", SetOf("character_id", "id", "level", "gold", "cash_point", "vip_step", "reason") },
        { "send_mail", SetOf("character_id", "owner", "item_id", "item", "quantity", "qty", "gold", "cash_point", "title", "body", "message", "reason") },
        { "recall_mail", SetOf("mail_id", "reason") },
        { "rates", SetOf("exp_rate", "gold_rate", "drop_rate", "key", "value", "reason") },
        { "kick", SetOf("account_id", "character_id", "target_type", "target_value", "reason") },
        { "mute", SetOf("account_id", "character_id", "id", "duration_minutes", "seconds", "reason") },
        { "ban", SetOf("account_id", "character_id", "target_type", "target_value", "duration_minutes", "duration", "reason") },
        { "unban", SetOf("ban_id", "account_id", "character_id", "reason") },
        { "broadcast", SetOf("message", "reason") },
        { "backup", SetOf("snapshot_id", "label", "reason") },
        { "rollback", SetOf("snapshot_id", "token", "reason") }
    };

    internal static GmCommandValidationResult ValidateCommand(string operatorRole, string commandId,
        IDictionary<string, string> parameters)
    {
        GmCommandValidationResult err = ValidateRoleAndCommand(operatorRole, commandId);
        if (err != null) { return err; }
        IDictionary<string, string> fields = parameters ?? new Dictionary<string, string>(StringComparer.Ordinal);
        err = ValidateFieldHygiene(operatorRole, commandId, fields);
        if (err != null) { return err; }
        err = ValidateCommandSchema(operatorRole, commandId, fields);
        return err ?? GmCommandValidationResult.Pass(commandId, operatorRole, BuildSafeForm(commandId, fields));
    }

    internal static GmBatchPreviewReport PreviewBatch(string operatorRole, IEnumerable<GmBatchCommandRequest> requests)
    {
        var results = new List<GmCommandValidationResult>();
        int accepted = 0, rejected = 0;
        if (requests != null)
        {
            foreach (GmBatchCommandRequest item in requests)
            {
                GmCommandValidationResult res = item == null
                    ? Fail(string.Empty, operatorRole, "NULL_REQUEST", "request", "批次条目为空")
                    : ValidateCommand(operatorRole, item.CommandId, item.Parameters);
                results.Add(res);
                if (res.IsValid) { accepted++; } else { rejected++; }
            }
        }
        return new GmBatchPreviewReport(operatorRole, results, accepted, rejected);
    }

    internal static string ExportAuditJson(GmBatchPreviewReport report)
    {
        if (report == null)
        {
            return "{\"operatorRole\":\"\",\"total\":0,\"accepted\":0,\"rejected\":0,\"allPassed\":true,\"entries\":[]}";
        }
        var sb = new StringBuilder();
        sb.Append("{\"operatorRole\":\"").Append(EscapeJson(report.OperatorRole)).Append("\",\"total\":")
          .Append(report.TotalCount.ToString(CultureInfo.InvariantCulture)).Append(",\"accepted\":")
          .Append(report.AcceptedCount.ToString(CultureInfo.InvariantCulture)).Append(",\"rejected\":")
          .Append(report.RejectedCount.ToString(CultureInfo.InvariantCulture)).Append(",\"allPassed\":")
          .Append(report.AllPassed ? "true" : "false").Append(",\"entries\":[");
        for (int i = 0; i < report.Results.Count; i++)
        {
            if (i > 0) { sb.Append(","); }
            GmCommandValidationResult e = report.Results[i];
            sb.Append("{\"commandId\":\"").Append(EscapeJson(e.CommandId)).Append("\",\"valid\":")
              .Append(e.IsValid ? "true" : "false").Append(",\"errorCode\":\"").Append(EscapeJson(e.ErrorCode))
              .Append("\",\"field\":\"").Append(EscapeJson(e.FieldName)).Append("\",\"message\":\"")
              .Append(EscapeJson(e.ErrorMessage)).Append("\"}");
        }
        return sb.Append("]}").ToString();
    }

    private static GmCommandValidationResult ValidateRoleAndCommand(string role, string cmd)
    {
        if (string.IsNullOrEmpty(role) || HasCtrl(role)) { return Fail(cmd, role, "INVALID_ROLE", "operator_role", "操作者角色缺失或含控制字符"); }
        if (role != RoleGmOperator && role != RoleSuperAdmin) { return Fail(cmd, role, "UNKNOWN_ROLE", "operator_role", "未授权的操作者角色"); }
        if (string.IsNullOrEmpty(cmd) || HasCtrl(cmd) || !AllowedFields.ContainsKey(cmd)) { return Fail(cmd, role, "UNKNOWN_COMMAND", "command_id", "未注册或非法的 GM 指令 ID"); }
        if (SuperAdminOnly.Contains(cmd) && role != RoleSuperAdmin) { return Fail(cmd, role, "FORBIDDEN_ROLE", "operator_role", "该高危指令仅限 SUPER_ADMIN 执行"); }
        return null;
    }

    private static GmCommandValidationResult ValidateFieldHygiene(string role, string cmd, IDictionary<string, string> fields)
    {
        HashSet<string> allowed = AllowedFields[cmd];
        foreach (KeyValuePair<string, string> kv in fields)
        {
            if (string.IsNullOrEmpty(kv.Key) || HasCtrl(kv.Key)) { return Fail(cmd, role, "INVALID_KEY", "key", "参数键为空或包含控制字符"); }
            if (!allowed.Contains(kv.Key)) { return Fail(cmd, role, "UNKNOWN_FIELD", kv.Key, "包含未声明的多余参数键"); }
            if (kv.Value == null || HasCtrl(kv.Value)) { return Fail(cmd, role, "CONTROL_CHAR", kv.Key, "参数值为空或包含 CRLF/NUL/控制字符"); }
        }
        return null;
    }

    private static GmCommandValidationResult ValidateCommandSchema(string r, string c, IDictionary<string, string> f)
    {
        switch (c)
        {
        case "edit_character":
            return FirstError(CheckAliasInt(r, c, f, "character_id", "id", 1L, long.MaxValue, true),
                CheckInt(r, c, f, "level", MinLevel, MaxLevel, false), CheckInt(r, c, f, "gold", 0L, MaxCurrency, false),
                CheckInt(r, c, f, "cash_point", 0L, MaxCurrency, false), CheckInt(r, c, f, "vip_step", 0L, MaxVipStep, false),
                CheckText(r, c, f, "reason", MaxReasonLength, false));
        case "send_mail": return ValidateSendMail(r, c, f);
        case "recall_mail":
            return FirstError(CheckInt(r, c, f, "mail_id", 1L, long.MaxValue, true), CheckText(r, c, f, "reason", MaxReasonLength, false));
        case "rates": return ValidateRates(r, c, f);
        case "kick": return FirstError(ValidateTarget(r, c, f), CheckText(r, c, f, "reason", MaxReasonLength, true));
        case "mute": return ValidateMute(r, c, f);
        case "ban": return ValidateBan(r, c, f);
        case "unban":
            return FirstError(CheckSingleId(r, c, f, "ban_id", "account_id", "character_id"), CheckText(r, c, f, "reason", MaxReasonLength, true));
        case "broadcast":
            return FirstError(CheckText(r, c, f, "message", MaxBroadcastLength, true), CheckText(r, c, f, "reason", MaxReasonLength, false));
        case "backup": return ValidateSnapshotCmd(r, c, f, "snapshot_id", "label", false);
        case "rollback": return ValidateSnapshotCmd(r, c, f, "snapshot_id", "token", true);
        default: return Fail(c, r, "UNKNOWN_COMMAND", "command_id", "未知指令");
        }
    }

    private static GmCommandValidationResult ValidateSendMail(string r, string c, IDictionary<string, string> f)
    {
        bool hasChar = f.ContainsKey("character_id"), hasOwner = f.ContainsKey("owner");
        if (hasChar == hasOwner) { return Fail(c, r, "MISSING_TARGET", "character_id", "必须且仅能指定 character_id 或 owner"); }
        bool hasItem = f.ContainsKey("item_id") || f.ContainsKey("item");
        bool hasQty = f.ContainsKey("quantity") || f.ContainsKey("qty");
        if (hasItem && !hasQty) { return Fail(c, r, "MISSING_FIELD", "quantity", "发放道具时必须指定 quantity"); }
        return FirstError(
            hasChar ? CheckInt(r, c, f, "character_id", 1L, long.MaxValue, true) : CheckInt(r, c, f, "owner", 0L, long.MaxValue, true),
            CheckAliasInt(r, c, f, "item_id", "item", 1L, long.MaxValue, false),
            CheckAliasInt(r, c, f, "quantity", "qty", MinItemQuantity, MaxItemQuantity, false),
            CheckInt(r, c, f, "gold", 0L, MaxCurrency, false), CheckInt(r, c, f, "cash_point", 0L, MaxCurrency, false),
            CheckText(r, c, f, "title", MaxTitleLength, false), CheckAliasText(r, c, f, "body", "message", MaxBodyLength),
            CheckText(r, c, f, "reason", MaxReasonLength, false));
    }

    private static GmCommandValidationResult ValidateRates(string r, string c, IDictionary<string, string> f)
    {
        bool hasNamed = f.ContainsKey("exp_rate") || f.ContainsKey("gold_rate") || f.ContainsKey("drop_rate");
        bool hasKv = f.ContainsKey("key") || f.ContainsKey("value");
        if (hasNamed == hasKv) { return Fail(c, r, "INVALID_SCHEMA", "rates", "必须使用命名倍率字段或 key/value 之一"); }
        if (hasNamed)
        {
            return FirstError(CheckDec(r, c, f, "exp_rate", false), CheckDec(r, c, f, "gold_rate", false),
                CheckDec(r, c, f, "drop_rate", false), CheckText(r, c, f, "reason", MaxReasonLength, true));
        }
        if (!f.ContainsKey("key") || !AllowedRateKeys.Contains(f["key"])) { return Fail(c, r, "INVALID_RATE_KEY", "key", "不支持的倍率配置项"); }
        return FirstError(CheckDec(r, c, f, "value", true), CheckText(r, c, f, "reason", MaxReasonLength, false));
    }

    private static GmCommandValidationResult ValidateMute(string r, string c, IDictionary<string, string> f)
    {
        GmCommandValidationResult targetErr = CheckSingleId(r, c, f, "account_id", "character_id", "id");
        bool hasMin = f.ContainsKey("duration_minutes"), hasSec = f.ContainsKey("seconds");
        if (hasMin == hasSec) { return FirstError(targetErr, Fail(c, r, "MISSING_DURATION", "duration_minutes", "必须指定禁言时长")); }
        return FirstError(targetErr,
            hasMin ? CheckInt(r, c, f, "duration_minutes", 1L, MaxMuteMinutes, true) : CheckInt(r, c, f, "seconds", 0L, MaxMuteSeconds, true),
            CheckText(r, c, f, "reason", MaxReasonLength, true));
    }

    private static GmCommandValidationResult ValidateBan(string r, string c, IDictionary<string, string> f)
    {
        if (f.ContainsKey("duration_minutes") && f.ContainsKey("duration"))
        {
            return Fail(c, r, "CONFLICTING_FIELDS", "duration_minutes", "不能同时指定 duration_minutes 与 duration");
        }
        return FirstError(ValidateTarget(r, c, f), CheckInt(r, c, f, "duration_minutes", 1L, MaxBanMinutes, false),
            CheckInt(r, c, f, "duration", 0L, MaxBanSeconds, false), CheckText(r, c, f, "reason", MaxReasonLength, true));
    }

    private static GmCommandValidationResult ValidateSnapshotCmd(string r, string c, IDictionary<string, string> f,
        string k1, string k2, bool required)
    {
        bool h1 = f.ContainsKey(k1), h2 = f.ContainsKey(k2);
        if (h1 && h2) { return Fail(c, r, "CONFLICTING_FIELDS", k1, "不能同时指定 " + k1 + " 与 " + k2); }
        if (required && !h1 && !h2) { return Fail(c, r, "MISSING_FIELD", k1, "必须指定 " + k1 + " 或 " + k2); }
        GmCommandValidationResult idErr = null;
        if (h1) { idErr = CheckSnapshotId(r, c, k1, f[k1]); }
        else if (h2) { idErr = CheckSnapshotId(r, c, k2, f[k2]); }
        return FirstError(idErr, CheckText(r, c, f, "reason", MaxReasonLength, false));
    }

    private static GmCommandValidationResult ValidateTarget(string r, string c, IDictionary<string, string> f)
    {
        bool hasDirect = f.ContainsKey("account_id") || f.ContainsKey("character_id");
        bool hasTyped = f.ContainsKey("target_type") || f.ContainsKey("target_value");
        if (hasDirect == hasTyped) { return Fail(c, r, "MISSING_TARGET", "account_id", "必须指定目标标识或 target_type/target_value"); }
        if (hasDirect) { return CheckAliasInt(r, c, f, "account_id", "character_id", 1L, long.MaxValue, true); }
        if (!f.ContainsKey("target_type") || !f.ContainsKey("target_value"))
        {
            return Fail(c, r, "MISSING_TARGET", "target_value", "target_type 与 target_value 必须成对出现");
        }
        string type = f["target_type"], val = f["target_value"];
        if (type == "ACCOUNT" || type == "CHARACTER")
        {
            return ParseStrictInt64(val, 1L, long.MaxValue) ? null : Fail(c, r, "OUT_OF_RANGE", "target_value", "目标编号必须为正整数");
        }
        if (type == "IP") { return IsValidIp(val) ? null : Fail(c, r, "INVALID_IP", "target_value", "非法的 IP 地址格式"); }
        return Fail(c, r, "INVALID_TARGET_TYPE", "target_type", "不支持的目标类型");
    }

    private static GmCommandValidationResult CheckSingleId(string r, string c, IDictionary<string, string> f,
        string k1, string k2, string k3)
    {
        string found = null;
        int count = 0;
        if (f.ContainsKey(k1)) { found = k1; count++; }
        if (f.ContainsKey(k2)) { found = k2; count++; }
        if (f.ContainsKey(k3)) { found = k3; count++; }
        return count == 1 ? CheckInt(r, c, f, found, 1L, long.MaxValue, true)
            : Fail(c, r, "MISSING_TARGET", k1, "必须且仅能指定一个目标 ID 字段");
    }

    private static GmCommandValidationResult CheckAliasInt(string r, string c, IDictionary<string, string> f,
        string k1, string k2, long min, long max, bool required)
    {
        bool h1 = f.ContainsKey(k1), h2 = f.ContainsKey(k2);
        if (h1 && h2) { return Fail(c, r, "CONFLICTING_FIELDS", k1, "不能同时指定 " + k1 + " 与 " + k2); }
        if (!h1 && !h2) { return required ? Fail(c, r, "MISSING_FIELD", k1, "必填字段缺失") : null; }
        return CheckInt(r, c, f, h1 ? k1 : k2, min, max, true);
    }

    private static GmCommandValidationResult CheckInt(string r, string c, IDictionary<string, string> f,
        string key, long min, long max, bool required)
    {
        string raw;
        if (!f.TryGetValue(key, out raw)) { return required ? Fail(c, r, "MISSING_FIELD", key, "必填整数字段缺失") : null; }
        return ParseStrictInt64(raw, min, max) ? null : Fail(c, r, "OUT_OF_RANGE", key, "字段 " + key + " 超出允许整数范围");
    }

    private static GmCommandValidationResult CheckDec(string r, string c, IDictionary<string, string> f, string key, bool required)
    {
        string raw;
        if (!f.TryGetValue(key, out raw)) { return required ? Fail(c, r, "MISSING_FIELD", key, "必填倍率字段缺失") : null; }
        return ParseStrictDecimal(raw, MinRate, MaxRate) ? null : Fail(c, r, "INVALID_RATE", key, "字段 " + key + " 必须为安全范围内的有限十进制数");
    }

    private static GmCommandValidationResult CheckAliasText(string r, string c, IDictionary<string, string> f,
        string k1, string k2, int maxLen)
    {
        if (f.ContainsKey(k1) && f.ContainsKey(k2)) { return Fail(c, r, "CONFLICTING_FIELDS", k1, "不能同时指定 " + k1 + " 与 " + k2); }
        if (f.ContainsKey(k1)) { return CheckText(r, c, f, k1, maxLen, false); }
        return f.ContainsKey(k2) ? CheckText(r, c, f, k2, maxLen, false) : null;
    }

    private static GmCommandValidationResult CheckText(string r, string c, IDictionary<string, string> f,
        string key, int maxLen, bool required)
    {
        string val;
        if (!f.TryGetValue(key, out val)) { return required ? Fail(c, r, "MISSING_FIELD", key, "必填文本字段缺失") : null; }
        if (string.IsNullOrEmpty(val) || val.Trim().Length == 0) { return required ? Fail(c, r, "EMPTY_TEXT", key, "必填文本不能为空") : null; }
        if (val.Length > maxLen) { return Fail(c, r, "TEXT_TOO_LONG", key, "文本长度超过安全上限"); }
        return HasInjection(val) ? Fail(c, r, "INJECTION_PAYLOAD", key, "检测到非法 JSON/脚本注入或控制字符") : null;
    }

    private static GmCommandValidationResult CheckSnapshotId(string r, string c, string key, string val)
    {
        if (string.IsNullOrEmpty(val) || val.Length > MaxSnapshotIdLength || val.Contains(".."))
        {
            return Fail(c, r, "INVALID_SNAPSHOT_ID", key, "快照标识为空、超长或包含路径穿越");
        }
        for (int i = 0; i < val.Length; i++)
        {
            char ch = val[i];
            bool ok = (ch >= 'A' && ch <= 'Z') || (ch >= 'a' && ch <= 'z') || (ch >= '0' && ch <= '9') || ch == '.' || ch == '_' || ch == '-';
            if (!ok) { return Fail(c, r, "INVALID_SNAPSHOT_ID", key, "快照标识仅允许 [A-Za-z0-9._-]"); }
        }
        return null;
    }

    private static bool ParseStrictInt64(string raw, long min, long max)
    {
        if (string.IsNullOrEmpty(raw)) { return false; }
        for (int i = 0; i < raw.Length; i++) { if (raw[i] < '0' || raw[i] > '9') { return false; } }
        long parsed;
        return long.TryParse(raw, NumberStyles.None, CultureInfo.InvariantCulture, out parsed) && parsed >= min && parsed <= max;
    }

    private static bool ParseStrictDecimal(string raw, decimal min, decimal max)
    {
        if (string.IsNullOrEmpty(raw) || raw[0] == '.' || raw[raw.Length - 1] == '.') { return false; }
        int dots = 0;
        for (int i = 0; i < raw.Length; i++)
        {
            if (raw[i] == '.') { dots++; }
            else if (raw[i] < '0' || raw[i] > '9') { return false; }
        }
        decimal parsed;
        return dots <= 1 && decimal.TryParse(raw, NumberStyles.AllowDecimalPoint, CultureInfo.InvariantCulture, out parsed)
            && parsed >= min && parsed <= max;
    }

    private static bool IsValidIp(string val)
    {
        if (string.IsNullOrEmpty(val) || val.Length > 45) { return false; }
        for (int i = 0; i < val.Length; i++)
        {
            char ch = val[i];
            bool ok = (ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f') || (ch >= 'A' && ch <= 'F') || ch == '.' || ch == ':';
            if (!ok) { return false; }
        }
        IPAddress parsed;
        return IPAddress.TryParse(val, out parsed);
    }

    private static bool HasCtrl(string val)
    {
        for (int i = 0; i < val.Length; i++) { if (val[i] <= 0x1F || val[i] == 0x7F) { return true; } }
        return false;
    }

    private static bool HasInjection(string val)
    {
        for (int i = 0; i < val.Length; i++)
        {
            char ch = val[i];
            if (ch <= 0x1F || ch == 0x7F || ch == '"' || ch == '\\' || ch == '{' || ch == '}' || ch == '<' || ch == '>') { return true; }
        }
        return false;
    }

    private static string BuildSafeForm(string cmd, IDictionary<string, string> fields)
    {
        var keys = new List<string>(fields.Keys);
        keys.Sort(StringComparer.Ordinal);
        var sb = new StringBuilder("action=").Append(Uri.EscapeDataString(cmd));
        for (int i = 0; i < keys.Count; i++)
        {
            sb.Append("&").Append(Uri.EscapeDataString(keys[i])).Append("=").Append(Uri.EscapeDataString(fields[keys[i]]));
        }
        return sb.ToString();
    }

    private static string EscapeJson(string text)
    {
        if (string.IsNullOrEmpty(text)) { return string.Empty; }
        var sb = new StringBuilder(text.Length);
        for (int i = 0; i < text.Length; i++)
        {
            char ch = text[i];
            if (ch == '"' || ch == '\\') { sb.Append('\\').Append(ch); }
            else if (ch <= 0x1F || ch == 0x7F) { sb.Append("\\u").Append(((int)ch).ToString("x4", CultureInfo.InvariantCulture)); }
            else { sb.Append(ch); }
        }
        return sb.ToString();
    }

    private static GmCommandValidationResult Fail(string cmd, string role, string code, string field, string msg)
    {
        return GmCommandValidationResult.Fail(cmd, role, code, field, msg);
    }

    private static GmCommandValidationResult FirstError(params GmCommandValidationResult[] checks)
    {
        for (int i = 0; i < checks.Length; i++) { if (checks[i] != null) { return checks[i]; } }
        return null;
    }

    private static HashSet<string> SetOf(params string[] items)
    {
        return new HashSet<string>(items, StringComparer.Ordinal);
    }
}
}
