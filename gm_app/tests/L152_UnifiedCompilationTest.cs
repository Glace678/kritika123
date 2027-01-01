// 【模块职责】联合编译回归测试：验证 GmBookmarks 与单一 GmBatchAuditExporter 承载的全部四项 L152 子能力在同一程序集内无冲突运行。
// 【上下游】与 GmBookmarks.cs、GmBatchAuditExporter.cs 联合编译并以 /main:Kritika.L152_UnifiedCompilationTest 运行。
// 【线程模型与不变量】纯内存与临时私有目录顺序执行，零网络副作用，不触碰真实配置或存档；严禁引入外部依赖。
// 【安全修改指南（供人类与轻量 AI 阅读）】保持 C# 5 / .NET 4.0+ 与 /warnaserror 兼容；修改 GmBatchAuditExporter 或 GmBookmarks 后须复跑本测试。
using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;

namespace Kritika
{
internal static class L152_UnifiedCompilationTest
{
    private static void Check(bool condition, string label)
    {
        if (!condition)
        {
            throw new InvalidOperationException("L152_UNIFIED_ASSERT_FAILED: " + label);
        }
    }

    private static void VerifySanitizerCapability()
    {
        string error;
        Check(GmBatchAuditExporter.ValidateSingleLineCommand("/build list", out error) && error.Length == 0,
            "single-line command valid");
        Check(!GmBatchAuditExporter.ValidateSingleLineCommand("/build\n/drop", out error) && error.Length > 0,
            "multiline command rejected");

        string parent;
        Check(GmBatchAuditExporter.TryGetNonEmptyParentDirectory("/tmp/kritika/audit.json", out parent)
            && parent == "/tmp/kritika", "parent directory extraction");
        Check(GmBatchAuditExporter.ValidateSafeLocalPath("sub/audit.json", "/tmp/kritika", out error)
            && error.Length == 0, "safe local path accepted");
        Check(!GmBatchAuditExporter.ValidateSafeLocalPath("../escape.json", "/tmp/kritika", out error)
            && error.Length > 0, "traversal path rejected");

        var dict = new Dictionary<string, object>();
        dict["name"] = "gm_audit";
        dict["ok"] = true;
        string name;
        bool ok;
        Check(GmBatchAuditExporter.TryGetRequiredString(dict, "name", out name) && name == "gm_audit",
            "required string reader");
        Check(GmBatchAuditExporter.TryGetRequiredBool(dict, "ok", out ok) && ok,
            "required bool reader");
    }

    private static void VerifyAuditSnapshotChainCapability(string tempRoot)
    {
        var parameters = new Dictionary<string, string>(StringComparer.Ordinal);
        parameters["gold"] = "500";
        parameters["target"] = "1001";
        var inputs = new List<GmAuditEntryInput>
        {
            new GmAuditEntryInput
            {
                Action = "send_mail",
                TargetScope = "character:1001",
                Valid = true,
                Conflict = false,
                Parameters = parameters
            }
        };
        DateTime ts = new DateTime(2026, 12, 31, 12, 0, 0, 0, DateTimeKind.Utc);
        GmAuditSnapshot snap = GmBatchAuditExporter.CreateSnapshot(
            "unified-batch-001", ts, "gm_unified", "SUPER_ADMIN", true, true, inputs);
        Check(GmBatchAuditExporter.VerifyAuditChain(snap).IsValid, "audit snapshot chain valid");
        string exported = GmBatchAuditExporter.ExportSnapshotToFile(snap, tempRoot, "chain/snap.json");
        Check(File.Exists(exported), "audit snapshot exported atomically");
    }

    private static void VerifyCommandValidatorAndPreviewCapability()
    {
        var validParams = new Dictionary<string, string>(StringComparer.Ordinal);
        validParams["message"] = "统一编译回归广播";
        GmCommandValidationResult ok = GmBatchAuditExporter.ValidateCommand("GM_OPERATOR", "broadcast", validParams);
        Check(ok.IsValid, "schema validator accepts valid broadcast");

        var batch = new List<GmBatchCommandRequest>
        {
            new GmBatchCommandRequest("broadcast", validParams),
            new GmBatchCommandRequest("backup", new Dictionary<string, string>(StringComparer.Ordinal))
        };
        GmBatchPreviewReport preview = GmBatchAuditExporter.PreviewBatch("GM_OPERATOR", batch);
        Check(preview.TotalCount == 2 && preview.AcceptedCount == 1 && preview.RejectedCount == 1 && !preview.AllPassed,
            "batch preview blocks forbidden backup for GM_OPERATOR");
        string previewJson = GmBatchAuditExporter.ExportAuditJson(preview);
        Check(previewJson.Contains("\"errorCode\":\"FORBIDDEN_ROLE\""), "preview audit json contains FORBIDDEN_ROLE");
    }

    private static void VerifyBatchDryRunAndDecoupling(string tempRoot)
    {
        string[] lines = new string[]
        {
            "broadcast | message=统一预演公告",
            "rates | key=experience; value=2.0"
        };
        List<GmBatchBookmarkItem> items = GmBatchDryRunEngine.ParseBatchBookmarks(lines);
        GmBatchDryRunReport report = GmBatchDryRunEngine.DryRunBatch("GM_OPERATOR", "gm_unified", items);
        Check(report.CanCommit && report.TotalCount == 2 && report.ErrorCount == 0 && report.ConflictCount == 0,
            "dry-run batch all green");

        string summary = GmBatchAuditExporter.FormatSummaryText(report);
        Check(summary.Contains("ALLOW"), "dry-run summary text contains ALLOW");
        string json = GmBatchAuditExporter.FormatJson(report);
        Check(json.Contains("\"canCommit\":true"), "dry-run json contains canCommit true");
        string reportPath = Path.Combine(tempRoot, "dryrun_report.json");
        string digest = GmBatchAuditExporter.ExportReportAtomic(reportPath, report);
        Check(digest.Length == 64 && File.Exists(reportPath), "dry-run report exported atomically");

        BindingFlags instanceFlags = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance | BindingFlags.DeclaredOnly;
        MethodInfo[] instanceMethods = typeof(GmBatchDryRunEngine).GetMethods(instanceFlags);
        Check(instanceMethods.Length == 0, "GmBatchDryRunEngine must declare zero instance methods");

        BindingFlags allFlags = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static | BindingFlags.Instance;
        Check(typeof(GmBatchDryRunEngine).GetMethod("PreviewActiveCommandBatch", allFlags) == null,
            "GmBatchDryRunEngine must not declare PreviewActiveCommandBatch");
        Check(typeof(GmBatchDryRunEngine).GetMethod("PreviewCommandBookmarkBatch", allFlags) == null,
            "GmBatchDryRunEngine must not declare PreviewCommandBookmarkBatch");
    }

    private static void Main()
    {
        string tempRoot = Path.Combine(Path.GetTempPath(), "kritika_l152_unified_" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(tempRoot);
        try
        {
            VerifySanitizerCapability();
            VerifyAuditSnapshotChainCapability(tempRoot);
            VerifyCommandValidatorAndPreviewCapability();
            VerifyBatchDryRunAndDecoupling(tempRoot);
            Console.WriteLine("L152_UnifiedCompilationTest: ALL 4 SUB-CAPABILITIES & DECOUPLING PASSED");
        }
        finally
        {
            if (Directory.Exists(tempRoot))
            {
                Directory.Delete(tempRoot, true);
            }
        }
    }
}
}
