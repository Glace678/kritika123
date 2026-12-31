// 【模块职责】验证 11 条 GM 指令强类型校验器合法基线与 50+ 恶意/越界 Fuzz 拦截率。
// 【上下游】独立入口调用 GmBatchAuditExporter，离线验证单条校验、批量预演与审计 JSON 导出。
// 【不变量】全内存执行，不创建 WinForms 窗口、不触碰真实存档与网络；兼容 C# 5 与 .NET 10。
// 【复核】在 Linux .NET 10 下以 LangVersion=5、TreatWarningsAsErrors=true 编译运行本测试。
using System;
using System.Collections.Generic;
using System.Globalization;

namespace Kritika
{
internal static class L152_CommandValidatorFuzzTest
{
    private sealed class FuzzCase
    {
        public readonly string Name;
        public readonly string Role;
        public readonly string CommandId;
        public readonly Dictionary<string, string> Params;
        public readonly string ExpectedErrorCode;

        public FuzzCase(string name, string role, string commandId,
            Dictionary<string, string> parameters, string expectedErrorCode)
        {
            Name = name;
            Role = role;
            CommandId = commandId;
            Params = parameters;
            ExpectedErrorCode = expectedErrorCode;
        }
    }

    private static void Check(bool condition, string message)
    {
        if (!condition)
        {
            throw new InvalidOperationException("L152_ASSERT_FAILED: " + message);
        }
    }

    private static Dictionary<string, string> Map(params string[] pairs)
    {
        var dict = new Dictionary<string, string>(StringComparer.Ordinal);
        for (int i = 0; i + 1 < pairs.Length; i += 2)
        {
            dict[pairs[i]] = pairs[i + 1];
        }
        return dict;
    }

    private static List<GmBatchCommandRequest> BuildValidBaselines()
    {
        return new List<GmBatchCommandRequest>
        {
            new GmBatchCommandRequest("edit_character", Map("character_id", "10001", "level", "70", "gold", "999999999999", "cash_point", "5000", "reason", "活动补偿")),
            new GmBatchCommandRequest("send_mail", Map("character_id", "10001", "item_id", "2001", "quantity", "99", "gold", "1000", "cash_point", "0", "title", "GM 发放奖励", "body", "自建服管理员发放", "reason", "活动发奖")),
            new GmBatchCommandRequest("recall_mail", Map("mail_id", "5501", "reason", "误发撤回")),
            new GmBatchCommandRequest("rates", Map("exp_rate", "2.5", "gold_rate", "1.5", "drop_rate", "10.0", "reason", "周末双倍")),
            new GmBatchCommandRequest("kick", Map("character_id", "10001", "reason", "异常掉线清理")),
            new GmBatchCommandRequest("mute", Map("account_id", "9001", "duration_minutes", "60", "reason", "刷屏禁言")),
            new GmBatchCommandRequest("ban", Map("account_id", "9002", "duration_minutes", "1440", "reason", "公平性校验/GM 处置")),
            new GmBatchCommandRequest("unban", Map("ban_id", "77", "reason", "申诉通过解封")),
            new GmBatchCommandRequest("broadcast", Map("message", "服务器运行正常，祝游戏愉快！")),
            new GmBatchCommandRequest("backup", Map("snapshot_id", "wal_2026-12-30.snap", "reason", "维护前快照")),
            new GmBatchCommandRequest("rollback", Map("snapshot_id", "wal_2026-12-30.snap", "reason", "异常回滚"))
        };
    }

    private static void VerifyAllValidBaselines()
    {
        List<GmBatchCommandRequest> baselines = BuildValidBaselines();
        Check(baselines.Count == 11, "must cover all 11 registered GM commands");
        for (int i = 0; i < baselines.Count; i++)
        {
            GmBatchCommandRequest req = baselines[i];
            string role = (req.CommandId == "backup" || req.CommandId == "rollback")
                ? GmBatchAuditExporter.RoleSuperAdmin
                : GmBatchAuditExporter.RoleGmOperator;
            GmCommandValidationResult res = GmBatchAuditExporter.ValidateCommand(role, req.CommandId, req.Parameters);
            Check(res.IsValid, "valid baseline rejected: " + req.CommandId + " -> " + res.ErrorCode + ":" + res.ErrorMessage);
            Check(res.NormalizedForm.StartsWith("action=" + req.CommandId, StringComparison.Ordinal), "normalized form prefix");
        }
        VerifyDialogCompatibleBaselines();
    }

    private static void VerifyDialogCompatibleBaselines()
    {
        Check(GmBatchAuditExporter.ValidateCommand("GM_OPERATOR", "edit_character",
            Map("id", "1", "level", "1", "vip_step", "20")).IsValid, "dialog edit_character");
        Check(GmBatchAuditExporter.ValidateCommand("GM_OPERATOR", "send_mail",
            Map("owner", "0", "title", "全服奖励", "message", "维护补偿", "gold", "0", "item", "101", "qty", "1")).IsValid, "dialog send_mail");
        Check(GmBatchAuditExporter.ValidateCommand("GM_OPERATOR", "rates",
            Map("key", "experience", "value", "0.1")).IsValid, "dialog rates");
        Check(GmBatchAuditExporter.ValidateCommand("GM_OPERATOR", "kick",
            Map("target_type", "IP", "target_value", "127.0.0.1", "reason", "本地踢出")).IsValid, "dialog kick IP");
        Check(GmBatchAuditExporter.ValidateCommand("GM_OPERATOR", "mute",
            Map("id", "1", "seconds", "0", "reason", "解除禁言")).IsValid, "dialog mute unmute");
        Check(GmBatchAuditExporter.ValidateCommand("GM_OPERATOR", "ban",
            Map("target_type", "ACCOUNT", "target_value", "42", "duration", "0", "reason", "永久封禁")).IsValid, "dialog ban permanent");
        Check(GmBatchAuditExporter.ValidateCommand("SUPER_ADMIN", "backup", null).IsValid, "dialog empty backup");
        Check(GmBatchAuditExporter.ValidateCommand("SUPER_ADMIN", "rollback",
            Map("token", "tok_001-ab.c")).IsValid, "dialog rollback token");
    }

    private static void AddRoleAndCommandFuzz(List<FuzzCase> list)
    {
        list.Add(new FuzzCase("F01_unknown_cmd", "SUPER_ADMIN", "drop_database", Map(), "UNKNOWN_COMMAND"));
        list.Add(new FuzzCase("F02_uppercase_cmd", "SUPER_ADMIN", "EDIT_CHARACTER", Map("character_id", "1"), "UNKNOWN_COMMAND"));
        list.Add(new FuzzCase("F03_mixedcase_cmd", "SUPER_ADMIN", "Send_Mail", Map("character_id", "1"), "UNKNOWN_COMMAND"));
        list.Add(new FuzzCase("F04_empty_cmd", "SUPER_ADMIN", "", Map(), "UNKNOWN_COMMAND"));
        list.Add(new FuzzCase("F05_crlf_cmd", "SUPER_ADMIN", "backup\r\n", Map(), "UNKNOWN_COMMAND"));
        list.Add(new FuzzCase("F06_gm_backup_forbidden", "GM_OPERATOR", "backup", Map(), "FORBIDDEN_ROLE"));
        list.Add(new FuzzCase("F07_gm_rollback_forbidden", "GM_OPERATOR", "rollback", Map("snapshot_id", "snap1"), "FORBIDDEN_ROLE"));
        list.Add(new FuzzCase("F08_empty_role", "", "broadcast", Map("message", "hi"), "INVALID_ROLE"));
        list.Add(new FuzzCase("F09_unknown_role", "READ_ONLY", "broadcast", Map("message", "hi"), "UNKNOWN_ROLE"));
        list.Add(new FuzzCase("F10_lowercase_role", "super_admin", "backup", Map(), "UNKNOWN_ROLE"));
        list.Add(new FuzzCase("F11_crlf_role", "SUPER_ADMIN\r\n", "backup", Map(), "INVALID_ROLE"));
        list.Add(new FuzzCase("F12_nul_role", "GM_OPERATOR\0", "broadcast", Map("message", "hi"), "INVALID_ROLE"));
    }

    private static void AddNumericBoundaryFuzz(List<FuzzCase> list)
    {
        list.Add(new FuzzCase("F13_neg_qty", "GM_OPERATOR", "send_mail", Map("character_id", "1", "item_id", "10", "quantity", "-1"), "OUT_OF_RANGE"));
        list.Add(new FuzzCase("F14_zero_qty", "GM_OPERATOR", "send_mail", Map("character_id", "1", "item_id", "10", "quantity", "0"), "OUT_OF_RANGE"));
        list.Add(new FuzzCase("F15_over_qty_100", "GM_OPERATOR", "send_mail", Map("character_id", "1", "item_id", "10", "quantity", "100"), "OUT_OF_RANGE"));
        list.Add(new FuzzCase("F16_missing_qty", "GM_OPERATOR", "send_mail", Map("character_id", "1", "item_id", "10"), "MISSING_FIELD"));
        list.Add(new FuzzCase("F17_int64_overflow_gold", "GM_OPERATOR", "edit_character", Map("character_id", "1", "gold", "9223372036854775808"), "OUT_OF_RANGE"));
        list.Add(new FuzzCase("F18_int64_overflow_charid", "GM_OPERATOR", "edit_character", Map("character_id", "9223372036854775808"), "OUT_OF_RANGE"));
        list.Add(new FuzzCase("F19_neg_gold", "GM_OPERATOR", "edit_character", Map("character_id", "1", "gold", "-100"), "OUT_OF_RANGE"));
        list.Add(new FuzzCase("F20_plus_gold", "GM_OPERATOR", "edit_character", Map("character_id", "1", "gold", "+100"), "OUT_OF_RANGE"));
        list.Add(new FuzzCase("F21_over_max_gold", "GM_OPERATOR", "edit_character", Map("character_id", "1", "gold", "1000000000000"), "OUT_OF_RANGE"));
        list.Add(new FuzzCase("F22_over_max_cash", "GM_OPERATOR", "edit_character", Map("character_id", "1", "cash_point", "1000000000000"), "OUT_OF_RANGE"));
        list.Add(new FuzzCase("F23_level_zero", "GM_OPERATOR", "edit_character", Map("character_id", "1", "level", "0"), "OUT_OF_RANGE"));
        list.Add(new FuzzCase("F24_level_negative", "GM_OPERATOR", "edit_character", Map("character_id", "1", "level", "-5"), "OUT_OF_RANGE"));
        list.Add(new FuzzCase("F25_level_71", "GM_OPERATOR", "edit_character", Map("character_id", "1", "level", "71"), "OUT_OF_RANGE"));
        list.Add(new FuzzCase("F26_level_non_numeric", "GM_OPERATOR", "edit_character", Map("character_id", "1", "level", "70a"), "OUT_OF_RANGE"));
        list.Add(new FuzzCase("F27_charid_zero", "GM_OPERATOR", "send_mail", Map("character_id", "0", "gold", "10"), "OUT_OF_RANGE"));
        list.Add(new FuzzCase("F28_mailid_zero", "GM_OPERATOR", "recall_mail", Map("mail_id", "0"), "OUT_OF_RANGE"));
        list.Add(new FuzzCase("F29_mute_zero_minutes", "GM_OPERATOR", "mute", Map("account_id", "1", "duration_minutes", "0", "reason", "test"), "OUT_OF_RANGE"));
        list.Add(new FuzzCase("F30_mute_over_max", "GM_OPERATOR", "mute", Map("account_id", "1", "duration_minutes", "43201", "reason", "test"), "OUT_OF_RANGE"));
        list.Add(new FuzzCase("F31_ban_over_max", "GM_OPERATOR", "ban", Map("account_id", "1", "duration_minutes", "525601", "reason", "test"), "OUT_OF_RANGE"));
    }

    private static void AddRatesAndSnapshotFuzz(List<FuzzCase> list)
    {
        list.Add(new FuzzCase("F32_rate_nan", "GM_OPERATOR", "rates", Map("exp_rate", "NaN", "reason", "test"), "INVALID_RATE"));
        list.Add(new FuzzCase("F33_rate_infinity", "GM_OPERATOR", "rates", Map("exp_rate", "Infinity", "reason", "test"), "INVALID_RATE"));
        list.Add(new FuzzCase("F34_rate_scientific", "GM_OPERATOR", "rates", Map("gold_rate", "1e2", "reason", "test"), "INVALID_RATE"));
        list.Add(new FuzzCase("F35_rate_too_low", "GM_OPERATOR", "rates", Map("drop_rate", "0.05", "reason", "test"), "INVALID_RATE"));
        list.Add(new FuzzCase("F36_rate_too_high", "GM_OPERATOR", "rates", Map("drop_rate", "10.1", "reason", "test"), "INVALID_RATE"));
        list.Add(new FuzzCase("F37_rate_negative", "GM_OPERATOR", "rates", Map("exp_rate", "-1.0", "reason", "test"), "INVALID_RATE"));
        list.Add(new FuzzCase("F38_rate_missing_reason", "GM_OPERATOR", "rates", Map("exp_rate", "2.0"), "MISSING_FIELD"));
        list.Add(new FuzzCase("F39_rate_unknown_key", "GM_OPERATOR", "rates", Map("key", "admin_backdoor", "value", "1.0"), "INVALID_RATE_KEY"));
        list.Add(new FuzzCase("F40_snap_traversal", "SUPER_ADMIN", "rollback", Map("snapshot_id", "../etc/passwd"), "INVALID_SNAPSHOT_ID"));
        list.Add(new FuzzCase("F41_snap_slash", "SUPER_ADMIN", "backup", Map("snapshot_id", "dir/snap1"), "INVALID_SNAPSHOT_ID"));
        list.Add(new FuzzCase("F42_snap_backslash", "SUPER_ADMIN", "rollback", Map("snapshot_id", "dir\\snap1"), "INVALID_SNAPSHOT_ID"));
        list.Add(new FuzzCase("F43_snap_double_dot", "SUPER_ADMIN", "rollback", Map("snapshot_id", "snap..1"), "INVALID_SNAPSHOT_ID"));
        list.Add(new FuzzCase("F44_snap_empty", "SUPER_ADMIN", "rollback", Map("snapshot_id", ""), "INVALID_SNAPSHOT_ID"));
        list.Add(new FuzzCase("F45_snap_too_long", "SUPER_ADMIN", "backup", Map("snapshot_id", new string('a', 65)), "INVALID_SNAPSHOT_ID"));
    }

    private static void AddInjectionAndSmugglingFuzz(List<FuzzCase> list)
    {
        list.Add(new FuzzCase("F46_crlf_broadcast", "GM_OPERATOR", "broadcast", Map("message", "hello\r\naction=backup"), "CONTROL_CHAR"));
        list.Add(new FuzzCase("F47_lf_reason", "GM_OPERATOR", "kick", Map("account_id", "1", "reason", "line1\nline2"), "CONTROL_CHAR"));
        list.Add(new FuzzCase("F48_cr_title", "GM_OPERATOR", "send_mail", Map("character_id", "1", "title", "bad\rtitle"), "CONTROL_CHAR"));
        list.Add(new FuzzCase("F49_nul_message", "GM_OPERATOR", "broadcast", Map("message", "hello\0world"), "CONTROL_CHAR"));
        list.Add(new FuzzCase("F50_del_char", "GM_OPERATOR", "broadcast", Map("message", "hello\x7Fworld"), "CONTROL_CHAR"));
        list.Add(new FuzzCase("F51_esc_char", "GM_OPERATOR", "broadcast", Map("message", "hello\x1B[31m"), "CONTROL_CHAR"));
        list.Add(new FuzzCase("F52_json_obj_inject", "GM_OPERATOR", "broadcast", Map("message", "{\"injected\":1}"), "INJECTION_PAYLOAD"));
        list.Add(new FuzzCase("F53_json_quote_breakout", "GM_OPERATOR", "kick", Map("account_id", "1", "reason", "ok\",\"role\":\"SUPER_ADMIN"), "INJECTION_PAYLOAD"));
        list.Add(new FuzzCase("F54_script_tag_inject", "GM_OPERATOR", "send_mail", Map("character_id", "1", "body", "<script>alert(1)</script>"), "INJECTION_PAYLOAD"));
        list.Add(new FuzzCase("F55_backslash_escape", "GM_OPERATOR", "unban", Map("ban_id", "1", "reason", "bad\\u0022reason"), "INJECTION_PAYLOAD"));
        list.Add(new FuzzCase("F56_unknown_extra_key", "GM_OPERATOR", "broadcast", Map("message", "hi", "smuggled", "1"), "UNKNOWN_FIELD"));
        list.Add(new FuzzCase("F57_crlf_in_key", "GM_OPERATOR", "broadcast", Map("message\r\n", "hi"), "INVALID_KEY"));
        list.Add(new FuzzCase("F58_overlong_broadcast", "GM_OPERATOR", "broadcast", Map("message", new string('x', 301)), "TEXT_TOO_LONG"));
        list.Add(new FuzzCase("F59_overlong_reason", "GM_OPERATOR", "kick", Map("account_id", "1", "reason", new string('r', 201)), "TEXT_TOO_LONG"));
        list.Add(new FuzzCase("F60_invalid_ip", "GM_OPERATOR", "ban", Map("target_type", "IP", "target_value", "999.999.1.1", "reason", "bad ip"), "INVALID_IP"));
    }

    private static int VerifyFuzzCases()
    {
        var cases = new List<FuzzCase>();
        AddRoleAndCommandFuzz(cases);
        AddNumericBoundaryFuzz(cases);
        AddRatesAndSnapshotFuzz(cases);
        AddInjectionAndSmugglingFuzz(cases);
        Check(cases.Count >= 50, "must have at least 50 fuzz cases, actual=" + cases.Count);
        for (int i = 0; i < cases.Count; i++)
        {
            FuzzCase fc = cases[i];
            GmCommandValidationResult res = GmBatchAuditExporter.ValidateCommand(fc.Role, fc.CommandId, fc.Params);
            Check(!res.IsValid, "fuzz case was NOT blocked: " + fc.Name);
            Check(res.ErrorCode == fc.ExpectedErrorCode,
                fc.Name + " expected " + fc.ExpectedErrorCode + " but got " + res.ErrorCode);
        }
        return cases.Count;
    }

    private static void VerifyBatchPreviewAndAuditJson()
    {
        var mixed = new List<GmBatchCommandRequest>
        {
            new GmBatchCommandRequest("send_mail", Map("character_id", "10001", "item_id", "2001", "quantity", "5", "reason", "正常发奖")),
            new GmBatchCommandRequest("send_mail", Map("character_id", "10001", "item_id", "2001", "quantity", "-3", "reason", "负数量")),
            new GmBatchCommandRequest("backup", Map("snapshot_id", "snap_1"))
        };
        GmBatchPreviewReport report = GmBatchAuditExporter.PreviewBatch("GM_OPERATOR", mixed);
        Check(report.TotalCount == 3 && report.AcceptedCount == 1 && report.RejectedCount == 2 && !report.AllPassed,
            "mixed batch preview counts");
        string json = GmBatchAuditExporter.ExportAuditJson(report);
        Check(json.Contains("\"operatorRole\":\"GM_OPERATOR\""), "json operatorRole");
        Check(json.Contains("\"accepted\":1,\"rejected\":2,\"allPassed\":false"), "json counts");
        Check(json.Contains("\"errorCode\":\"OUT_OF_RANGE\""), "json out_of_range");
        Check(json.Contains("\"errorCode\":\"FORBIDDEN_ROLE\""), "json forbidden_role");
        Check(!json.Contains("\r") && !json.Contains("\n"), "audit json must be single-line safe");
    }

    private static void Main()
    {
        VerifyAllValidBaselines();
        int fuzzCount = VerifyFuzzCases();
        VerifyBatchPreviewAndAuditJson();
        Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
            "L152_OK: valid_baselines=11/11 fuzz_blocked={0}/{0} batch_audit=PASS", fuzzCount));
    }
}
}
