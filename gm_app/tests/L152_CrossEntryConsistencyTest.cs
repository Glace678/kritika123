// 【模块职责】验证 GmBatchDryRunEngine.DryRunBatch 与 GmBatchAuditExporter.ValidateCommand 跨入口 100% 判定一致性。
// 【上下游】同时调用 GmBookmarks.cs 与 GmBatchAuditExporter_pr81.cs，核验 11 条命令基线、原版边界与 65 组 Fuzz 拦截一致率。
// 【不变量】纯内存离线执行，无网络与磁盘副作用，兼容 C# 5 / .NET 4.0+ 与 /warnaserror。
// 【复核】在 Linux .NET 10 下以 LangVersion=5、TreatWarningsAsErrors=true 编译运行本测试，全部通过即证双入口零分歧。
using System;
using System.Collections.Generic;
using System.Globalization;

namespace Kritika
{
internal static class L152_CrossEntryConsistencyTest
{
    private sealed class ParityCase
    {
        public readonly string Name, Role, CommandId;
        public readonly Dictionary<string, string> Params;
        public readonly bool ExpectPass;

        public ParityCase(string name, string role, string commandId, Dictionary<string, string> parameters, bool expectPass)
        {
            Name = name;
            Role = role;
            CommandId = commandId;
            Params = parameters;
            ExpectPass = expectPass;
        }
    }

    private static void Check(bool condition, string message)
    {
        if (!condition) { throw new InvalidOperationException("L152_PARITY_FAILED: " + message); }
    }

    private static Dictionary<string, string> Map(params string[] pairs)
    {
        var dict = new Dictionary<string, string>(StringComparer.Ordinal);
        for (int i = 0; i + 1 < pairs.Length; i += 2) { dict[pairs[i]] = pairs[i + 1]; }
        return dict;
    }

    private static void AssertParity(ParityCase tc)
    {
        GmCommandValidationResult strong = GmBatchAuditExporter.ValidateCommand(tc.Role, tc.CommandId, tc.Params);
        var item = new GmBatchBookmarkItem
        {
            Sequence = 1,
            Action = tc.CommandId,
            Parameters = tc.Params == null
                ? new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase)
                : new Dictionary<string, string>(tc.Params, StringComparer.OrdinalIgnoreCase)
        };
        GmBatchDryRunReport dryRun = GmBatchDryRunEngine.DryRunBatch(tc.Role, "gm_parity", new List<GmBatchBookmarkItem> { item });
        Check(strong.IsValid == tc.ExpectPass,
            tc.Name + " ValidateCommand expected " + tc.ExpectPass + " got " + strong.IsValid + " (" + strong.ErrorCode + ":" + strong.ErrorMessage + ")");
        Check(dryRun.CanCommit == tc.ExpectPass,
            tc.Name + " DryRunBatch expected " + tc.ExpectPass + " got " + dryRun.CanCommit + " (" + dryRun.GateReason + ")");
        Check(strong.IsValid == dryRun.CanCommit,
            tc.Name + " parity mismatch: ValidateCommand=" + strong.IsValid + " vs DryRunBatch=" + dryRun.CanCommit);
    }

    private static List<ParityCase> BuildBaselineAndBoundaryCases()
    {
        var list = new List<ParityCase>();
        list.Add(new ParityCase("B01_edit_character", "GM_OPERATOR", "edit_character", Map("character_id", "10001", "level", "70", "gold", "999999999999", "cash_point", "999999999999", "reason", "活动补偿"), true));
        list.Add(new ParityCase("B02_send_mail", "GM_OPERATOR", "send_mail", Map("character_id", "10001", "item_id", "2001", "quantity", "99", "gold", "1000", "cash_point", "0", "title", "GM 发放奖励", "body", "自建服管理员发放", "reason", "活动发奖"), true));
        list.Add(new ParityCase("B03_recall_mail", "GM_OPERATOR", "recall_mail", Map("mail_id", "5501", "reason", "误发撤回"), true));
        list.Add(new ParityCase("B04_rates_named", "GM_OPERATOR", "rates", Map("exp_rate", "2.5", "gold_rate", "1.5", "drop_rate", "10.0", "reason", "周末双倍"), true));
        list.Add(new ParityCase("B05_kick", "GM_OPERATOR", "kick", Map("character_id", "10001", "reason", "异常掉线清理"), true));
        list.Add(new ParityCase("B06_mute", "GM_OPERATOR", "mute", Map("account_id", "9001", "duration_minutes", "60", "reason", "刷屏禁言"), true));
        list.Add(new ParityCase("B07_ban", "GM_OPERATOR", "ban", Map("account_id", "9002", "duration_minutes", "1440", "reason", "公平性校验"), true));
        list.Add(new ParityCase("B08_unban", "GM_OPERATOR", "unban", Map("ban_id", "77", "reason", "申诉通过解封"), true));
        list.Add(new ParityCase("B09_broadcast", "GM_OPERATOR", "broadcast", Map("message", new string('a', 300)), true));
        list.Add(new ParityCase("B10_backup", "SUPER_ADMIN", "backup", Map("snapshot_id", "wal_2026-12-30.snap", "reason", "维护前快照"), true));
        list.Add(new ParityCase("B11_rollback", "SUPER_ADMIN", "rollback", Map("snapshot_id", "wal_2026-12-30.snap", "reason", "异常回滚"), true));
        list.Add(new ParityCase("D01_dialog_edit", "GM_OPERATOR", "edit_character", Map("id", "1", "level", "1", "vip_step", "20"), true));
        list.Add(new ParityCase("D02_dialog_mail", "GM_OPERATOR", "send_mail", Map("owner", "0", "title", "全服奖励", "message", "维护补偿", "gold", "0", "item", "101", "qty", "99"), true));
        list.Add(new ParityCase("D03_dialog_rates_min", "GM_OPERATOR", "rates", Map("key", "experience", "value", "0.1"), true));
        list.Add(new ParityCase("D04_dialog_rates_max", "GM_OPERATOR", "rates", Map("key", "gold", "value", "10.0"), true));
        list.Add(new ParityCase("D05_dialog_kick_ip", "GM_OPERATOR", "kick", Map("target_type", "IP", "target_value", "127.0.0.1", "reason", "本地踢出"), true));
        list.Add(new ParityCase("D06_dialog_mute_zero", "GM_OPERATOR", "mute", Map("id", "1", "seconds", "0", "reason", "解除禁言"), true));
        list.Add(new ParityCase("D07_dialog_ban_max", "GM_OPERATOR", "ban", Map("target_type", "ACCOUNT", "target_value", "42", "duration", "31536000", "reason", "满一年封禁"), true));
        list.Add(new ParityCase("D08_dialog_backup_empty", "SUPER_ADMIN", "backup", null, true));
        list.Add(new ParityCase("D09_dialog_rollback_tok", "SUPER_ADMIN", "rollback", Map("token", "tok_001-ab.c"), true));
        return list;
    }

    private static void AddRoleAndNumericFuzz(List<ParityCase> list)
    {
        list.Add(new ParityCase("F01_unknown_cmd", "SUPER_ADMIN", "drop_database", Map(), false));
        list.Add(new ParityCase("F02_uppercase_cmd", "SUPER_ADMIN", "EDIT_CHARACTER", Map("character_id", "1"), false));
        list.Add(new ParityCase("F03_mixedcase_cmd", "SUPER_ADMIN", "Send_Mail", Map("character_id", "1"), false));
        list.Add(new ParityCase("F04_empty_cmd", "SUPER_ADMIN", "", Map(), false));
        list.Add(new ParityCase("F05_crlf_cmd", "SUPER_ADMIN", "backup\r\n", Map(), false));
        list.Add(new ParityCase("F06_gm_backup_forbidden", "GM_OPERATOR", "backup", Map(), false));
        list.Add(new ParityCase("F07_gm_rollback_forbidden", "GM_OPERATOR", "rollback", Map("snapshot_id", "snap1"), false));
        list.Add(new ParityCase("F08_empty_role", "", "broadcast", Map("message", "hi"), false));
        list.Add(new ParityCase("F09_unknown_role", "READ_ONLY", "broadcast", Map("message", "hi"), false));
        list.Add(new ParityCase("F10_lowercase_role", "super_admin", "backup", Map(), false));
        list.Add(new ParityCase("F11_crlf_role", "SUPER_ADMIN\r\n", "backup", Map(), false));
        list.Add(new ParityCase("F12_nul_role", "GM_OPERATOR\0", "broadcast", Map("message", "hi"), false));
        list.Add(new ParityCase("F13_neg_qty", "GM_OPERATOR", "send_mail", Map("character_id", "1", "item_id", "10", "quantity", "-1"), false));
        list.Add(new ParityCase("F14_zero_qty", "GM_OPERATOR", "send_mail", Map("character_id", "1", "item_id", "10", "quantity", "0"), false));
        list.Add(new ParityCase("F15_over_qty_100", "GM_OPERATOR", "send_mail", Map("character_id", "1", "item_id", "10", "quantity", "100"), false));
        list.Add(new ParityCase("F16_missing_qty", "GM_OPERATOR", "send_mail", Map("character_id", "1", "item_id", "10"), false));
        list.Add(new ParityCase("F17_int64_overflow_gold", "GM_OPERATOR", "edit_character", Map("character_id", "1", "gold", "9223372036854775808"), false));
        list.Add(new ParityCase("F18_int64_overflow_charid", "GM_OPERATOR", "edit_character", Map("character_id", "9223372036854775808"), false));
        list.Add(new ParityCase("F19_neg_gold", "GM_OPERATOR", "edit_character", Map("character_id", "1", "gold", "-100"), false));
        list.Add(new ParityCase("F20_plus_gold", "GM_OPERATOR", "edit_character", Map("character_id", "1", "gold", "+100"), false));
        list.Add(new ParityCase("F21_over_max_gold", "GM_OPERATOR", "edit_character", Map("character_id", "1", "gold", "1000000000000"), false));
        list.Add(new ParityCase("F22_over_max_cash", "GM_OPERATOR", "edit_character", Map("character_id", "1", "cash_point", "1000000000000"), false));
        list.Add(new ParityCase("F23_level_zero", "GM_OPERATOR", "edit_character", Map("character_id", "1", "level", "0"), false));
        list.Add(new ParityCase("F24_level_negative", "GM_OPERATOR", "edit_character", Map("character_id", "1", "level", "-5"), false));
        list.Add(new ParityCase("F25_level_71", "GM_OPERATOR", "edit_character", Map("character_id", "1", "level", "71"), false));
        list.Add(new ParityCase("F26_level_non_numeric", "GM_OPERATOR", "edit_character", Map("character_id", "1", "level", "70a"), false));
        list.Add(new ParityCase("F27_charid_zero", "GM_OPERATOR", "send_mail", Map("character_id", "0", "gold", "10"), false));
        list.Add(new ParityCase("F28_mailid_zero", "GM_OPERATOR", "recall_mail", Map("mail_id", "0"), false));
        list.Add(new ParityCase("F29_mute_zero_minutes", "GM_OPERATOR", "mute", Map("account_id", "1", "duration_minutes", "0", "reason", "test"), false));
        list.Add(new ParityCase("F30_mute_over_max", "GM_OPERATOR", "mute", Map("account_id", "1", "duration_minutes", "43201", "reason", "test"), false));
        list.Add(new ParityCase("F31_ban_over_max_min", "GM_OPERATOR", "ban", Map("account_id", "1", "duration_minutes", "525601", "reason", "test"), false));
    }

    private static void AddRatesSnapshotAndInjectionFuzz(List<ParityCase> list)
    {
        list.Add(new ParityCase("F32_rate_nan", "GM_OPERATOR", "rates", Map("exp_rate", "NaN", "reason", "test"), false));
        list.Add(new ParityCase("F33_rate_infinity", "GM_OPERATOR", "rates", Map("exp_rate", "Infinity", "reason", "test"), false));
        list.Add(new ParityCase("F34_rate_scientific", "GM_OPERATOR", "rates", Map("gold_rate", "1e2", "reason", "test"), false));
        list.Add(new ParityCase("F35_rate_too_low", "GM_OPERATOR", "rates", Map("drop_rate", "0.05", "reason", "test"), false));
        list.Add(new ParityCase("F36_rate_too_high", "GM_OPERATOR", "rates", Map("drop_rate", "10.1", "reason", "test"), false));
        list.Add(new ParityCase("F37_rate_negative", "GM_OPERATOR", "rates", Map("exp_rate", "-1.0", "reason", "test"), false));
        list.Add(new ParityCase("F38_rate_missing_reason", "GM_OPERATOR", "rates", Map("exp_rate", "2.0"), false));
        list.Add(new ParityCase("F39_rate_unknown_key", "GM_OPERATOR", "rates", Map("key", "admin_backdoor", "value", "1.0"), false));
        list.Add(new ParityCase("F40_snap_traversal", "SUPER_ADMIN", "rollback", Map("snapshot_id", "../etc/passwd"), false));
        list.Add(new ParityCase("F41_snap_slash", "SUPER_ADMIN", "backup", Map("snapshot_id", "dir/snap1"), false));
        list.Add(new ParityCase("F42_snap_backslash", "SUPER_ADMIN", "rollback", Map("snapshot_id", "dir\\snap1"), false));
        list.Add(new ParityCase("F43_snap_double_dot", "SUPER_ADMIN", "rollback", Map("snapshot_id", "snap..1"), false));
        list.Add(new ParityCase("F44_snap_empty", "SUPER_ADMIN", "rollback", Map("snapshot_id", ""), false));
        list.Add(new ParityCase("F45_snap_too_long", "SUPER_ADMIN", "backup", Map("snapshot_id", new string('a', 65)), false));
        list.Add(new ParityCase("F46_crlf_broadcast", "GM_OPERATOR", "broadcast", Map("message", "hello\r\naction=backup"), false));
        list.Add(new ParityCase("F47_lf_reason", "GM_OPERATOR", "kick", Map("account_id", "1", "reason", "line1\nline2"), false));
        list.Add(new ParityCase("F48_cr_title", "GM_OPERATOR", "send_mail", Map("character_id", "1", "title", "bad\rtitle"), false));
        list.Add(new ParityCase("F49_nul_message", "GM_OPERATOR", "broadcast", Map("message", "hello\0world"), false));
        list.Add(new ParityCase("F50_del_char", "GM_OPERATOR", "broadcast", Map("message", "hello\x7Fworld"), false));
        list.Add(new ParityCase("F51_esc_char", "GM_OPERATOR", "broadcast", Map("message", "hello\x1B[31m"), false));
        list.Add(new ParityCase("F52_json_obj_inject", "GM_OPERATOR", "broadcast", Map("message", "{\"injected\":1}"), false));
        list.Add(new ParityCase("F53_json_quote_breakout", "GM_OPERATOR", "kick", Map("account_id", "1", "reason", "ok\",\"role\":\"SUPER_ADMIN"), false));
        list.Add(new ParityCase("F54_script_tag_inject", "GM_OPERATOR", "send_mail", Map("character_id", "1", "body", "<script>alert(1)</script>"), false));
        list.Add(new ParityCase("F55_backslash_escape", "GM_OPERATOR", "unban", Map("ban_id", "1", "reason", "bad\\u0022reason"), false));
        list.Add(new ParityCase("F56_unknown_extra_key", "GM_OPERATOR", "broadcast", Map("message", "hi", "smuggled", "1"), false));
        list.Add(new ParityCase("F57_crlf_in_key", "GM_OPERATOR", "broadcast", Map("message\r\n", "hi"), false));
        list.Add(new ParityCase("F58_overlong_broadcast", "GM_OPERATOR", "broadcast", Map("message", new string('x', 301)), false));
        list.Add(new ParityCase("F59_overlong_reason", "GM_OPERATOR", "kick", Map("account_id", "1", "reason", new string('r', 201)), false));
        list.Add(new ParityCase("F60_invalid_ip", "GM_OPERATOR", "ban", Map("target_type", "IP", "target_value", "999.999.1.1", "reason", "bad ip"), false));
        list.Add(new ParityCase("F61_ban_over_max_sec", "GM_OPERATOR", "ban", Map("target_type", "ACCOUNT", "target_value", "42", "duration", "31536001", "reason", "over 1 year"), false));
        list.Add(new ParityCase("F62_rate_kv_10_5", "GM_OPERATOR", "rates", Map("key", "experience", "value", "10.5"), false));
        list.Add(new ParityCase("F63_qty_100_alias", "GM_OPERATOR", "send_mail", Map("owner", "1001", "item", "101", "qty", "100"), false));
        list.Add(new ParityCase("F64_admin_override_key", "GM_OPERATOR", "edit_character", Map("id", "1001", "level", "50", "admin_override", "1"), false));
        list.Add(new ParityCase("F65_extra_sql_key", "GM_OPERATOR", "broadcast", Map("message", "hi", "extra_sql", "x"), false));
    }

    private static void Main()
    {
        List<ParityCase> baselines = BuildBaselineAndBoundaryCases();
        for (int i = 0; i < baselines.Count; i++) { AssertParity(baselines[i]); }
        var fuzz = new List<ParityCase>();
        AddRoleAndNumericFuzz(fuzz);
        AddRatesSnapshotAndInjectionFuzz(fuzz);
        Check(fuzz.Count >= 60, "expected >= 60 fuzz parity cases, got " + fuzz.Count);
        for (int i = 0; i < fuzz.Count; i++) { AssertParity(fuzz[i]); }
        Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
            "L152_CROSS_ENTRY_PARITY_OK: valid_parity={0}/{0} fuzz_parity={1}/{1}", baselines.Count, fuzz.Count));
    }
}
}
