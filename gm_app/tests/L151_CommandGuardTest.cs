// 【模块职责】离线检验全部 11 项高危 GM 写指令的强确认口令、参数校验与 1500ms 防双击冷却闸门。
// 【上游入口与下游输出】用 /main:Kritika.L151CommandGuardTest 联合 KritikaGM.sources 独立编译并返回测试回执。
// 【线程模型与不变量】并发线程仅验证进程内原子冷却闸门，不创建 WinForms 窗口、不发起网络请求。
// 【安全修改指南（供人类与轻量 AI 阅读）】新增或修改 GM 写指令时须同步补齐本测试覆盖，离线单测不可替代 Windows GUI 实测。
using System;
using System.Collections.Generic;
using System.Threading;

namespace Kritika
{
internal static class L151CommandGuardTest
{
    private static void Check(bool condition, string label)
    {
        if (!condition)
        {
            throw new InvalidOperationException("L151CommandGuardTest failed: " + label);
        }
    }

    private static void VerifyAllElevenActionsConfirmation()
    {
        Check(GmCommandGuard.AllWriteActions.Length == 11, "must cover all 11 write actions");
        var cases = new string[][] {
            new string[] { "edit_character", "10086", "10086" },
            new string[] { "send_mail", "2048", "2048" },
            new string[] { "recall_mail", "mail-99", "mail-99" },
            new string[] { "rates", "gold", "CONFIRM-RATES" },
            new string[] { "kick", "char-77", "char-77" },
            new string[] { "mute", "3001", "3001" },
            new string[] { "ban", "acc-bad-01", "acc-bad-01" },
            new string[] { "unban", "ban-55", "ban-55" },
            new string[] { "broadcast", "全服维护通知", "CONFIRM-BROADCAST" },
            new string[] { "backup", "", "CONFIRM-BACKUP" },
            new string[] { "rollback", "rb-token-01", "CONFIRM-ROLLBACK" }
        };

        Check(cases.Length == 11, "test matrix covers 11 actions");
        for (int i = 0; i < cases.Length; i++)
        {
            string action = cases[i][0];
            string target = cases[i][1];
            string expected = cases[i][2];
            Check(GmCommandGuard.IsKnownWriteAction(action), "known action: " + action);
            Check(GmCommandGuard.ExpectedToken(action, target) == expected, "expected token: " + action);
            Check(GmCommandGuard.EvaluateConfirmation(action, target, expected), "exact pass: " + action);
            Check(GmCommandGuard.EvaluateConfirmation(action, target, "  " + expected + "  "), "trimmed pass: " + action);
            Check(!GmCommandGuard.EvaluateConfirmation(action, target, ""), "empty blocked: " + action);
            Check(!GmCommandGuard.EvaluateConfirmation(action, target, "WRONG-TOKEN"), "wrong blocked: " + action);
            Check(!GmCommandGuard.EvaluateConfirmation(action, target, expected.ToLowerInvariant() + "x"),
                "mismatch blocked: " + action);
        }

        Check(!GmCommandGuard.IsKnownWriteAction("unknown_action"), "unknown action rejected");
        Check(!GmCommandGuard.EvaluateConfirmation("unknown_action", "1", "1"), "unknown action fail-closed");
        Check(!GmCommandGuard.EvaluateConfirmation("ban", "", ""), "empty target fail-closed");
        Check(!GmCommandGuard.EvaluateConfirmation("backup", "", "confirm-backup"), "case-sensitive block");
    }

    private static void VerifyGlobalMailAndValidation()
    {
        Check(GmCommandGuard.ExpectedToken("send_mail", "0") == "CONFIRM-ALL-MAIL",
            "send_mail owner=0 requires CONFIRM-ALL-MAIL");
        Check(!GmCommandGuard.EvaluateConfirmation("send_mail", "0", "0"),
            "send_mail owner=0 rejects literal 0");
        Check(GmCommandGuard.EvaluateConfirmation("send_mail", "0", "CONFIRM-ALL-MAIL"),
            "send_mail owner=0 accepts CONFIRM-ALL-MAIL");
        Check(!GmCommandGuard.EvaluateConfirmation("send_mail", "", ""),
            "send_mail empty owner blocked");

        string err;
        var emptyMail = GmCommandGuard.ParseForm("action=send_mail&owner=&title=test");
        Check(!GmCommandGuard.ValidateRequiredFields("send_mail", emptyMail, out err),
            "empty send_mail owner fails validation");

        var globalMail = GmCommandGuard.ParseForm("action=send_mail&owner=0&title=test");
        Check(GmCommandGuard.ValidateRequiredFields("send_mail", globalMail, out err),
            "explicit owner=0 passes field validation");
        string summary = GmCommandGuard.BuildSummary("send_mail", "GM 发放邮件", globalMail);
        Check(summary.IndexOf("CONFIRM-ALL-MAIL", StringComparison.Ordinal) >= 0,
            "summary shows CONFIRM-ALL-MAIL");

        VerifyRequiredTargetRejectsEmpty("edit_character", "action=edit_character&id=");
        VerifyRequiredTargetRejectsEmpty("recall_mail", "action=recall_mail&mail_id=");
        VerifyRequiredTargetRejectsEmpty("kick", "action=kick&target_type=CHARACTER&target_value=");
        VerifyRequiredTargetRejectsEmpty("mute", "action=mute&id=&seconds=300");
        VerifyRequiredTargetRejectsEmpty("ban", "action=ban&target_type=ACCOUNT&target_value=");
        VerifyRequiredTargetRejectsEmpty("unban", "action=unban&ban_id=");
        VerifyRequiredTargetRejectsEmpty("broadcast", "action=broadcast&message=");
        VerifyRequiredTargetRejectsEmpty("rollback", "action=rollback&token=");
        VerifyRequiredTargetRejectsEmpty("rates", "action=rates&key=gold&value=");

        var backupFields = GmCommandGuard.ParseForm("action=backup");
        Check(GmCommandGuard.ValidateRequiredFields("backup", backupFields, out err),
            "backup action passes validation");
    }

    private static void VerifyRequiredTargetRejectsEmpty(string action, string form)
    {
        string err;
        Dictionary<string, string> parsed = GmCommandGuard.ParseForm(form);
        Check(!GmCommandGuard.ValidateRequiredFields(action, parsed, out err),
            "empty required field rejected for " + action);
        Check(!string.IsNullOrEmpty(err), "validation error message present for " + action);
    }

    private static void VerifyCooldownWindow()
    {
        GmCommandGuard.ResetCooldown();
        long baseTime = 1700000000000L;
        long remaining;
        Check(!GmCommandGuard.IsInCooldown(baseTime, out remaining) && remaining == 0L,
            "initial state not in cooldown");
        Check(GmCommandGuard.TryAcquireCooldown(baseTime, out remaining) && remaining == 0L,
            "first acquire succeeds");

        Check(!GmCommandGuard.TryAcquireCooldown(baseTime, out remaining) && remaining == 1500L,
            "same-ms double click blocked");
        Check(!GmCommandGuard.TryAcquireCooldown(baseTime + 1L, out remaining) && remaining == 1499L,
            "+1ms double click blocked");
        Check(!GmCommandGuard.TryAcquireCooldown(baseTime + 750L, out remaining) && remaining == 750L,
            "+750ms double click blocked");
        Check(!GmCommandGuard.TryAcquireCooldown(baseTime + 1499L, out remaining) && remaining == 1L,
            "+1499ms double click blocked");
        Check(GmCommandGuard.IsInCooldown(baseTime + 1499L, out remaining) && remaining == 1L,
            "IsInCooldown reports remaining 1ms");

        Check(!GmCommandGuard.IsInCooldown(baseTime + 1500L, out remaining) && remaining == 0L,
            "cooldown expires at +1500ms");
        Check(GmCommandGuard.TryAcquireCooldown(baseTime + 1500L, out remaining) && remaining == 0L,
            "acquire succeeds at +1500ms");
        Check(!GmCommandGuard.TryAcquireCooldown(baseTime + 2999L),
            "second window blocks at +2999ms");
        Check(GmCommandGuard.TryAcquireCooldown(baseTime + 3000L),
            "second window expires at +3000ms");
    }

    private static void VerifyConcurrentCooldownRace()
    {
        GmCommandGuard.ResetCooldown();
        const int workers = 8;
        int wins = 0;
        var gate = new ManualResetEvent(false);
        var threads = new Thread[workers];
        long ts = 1800000000000L;
        for (int i = 0; i < workers; i++)
        {
            threads[i] = new Thread((ThreadStart)delegate
            {
                gate.WaitOne();
                if (GmCommandGuard.TryAcquireCooldown(ts))
                {
                    Interlocked.Increment(ref wins);
                }
            });
            threads[i].Start();
        }
        gate.Set();
        for (int i = 0; i < workers; i++)
        {
            Check(threads[i].Join(5000), "worker thread finished");
        }
        Check(wins == 1, "exactly one thread wins concurrent cooldown race");
        GmCommandGuard.ResetCooldown();
    }

    private static void Main()
    {
        VerifyAllElevenActionsConfirmation();
        VerifyGlobalMailAndValidation();
        VerifyCooldownWindow();
        VerifyConcurrentCooldownRace();
        Console.WriteLine("L151CommandGuardTest PASSED: 11/11 actions confirmed, owner=0 guarded, 1500ms cooldown verified.");
    }
}
}
