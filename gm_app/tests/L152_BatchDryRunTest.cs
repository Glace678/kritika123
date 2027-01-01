// 【模块职责】检验 L152 批量书签 Dry-Run 预演、冲突阻断、全绿门禁、回滚清单与书签读写边界加固。
// 【上下游】直接测试 GmBookmarks.cs 与 GmBatchAuditExporter.cs，独立 /main:Kritika.L152_BatchDryRunTest 运行。
// 【不变量】全内存与临时私有目录测试，零网络连接，不触碰用户真实 servers.txt 或存档文件。
// 【复核】用 C# 5 + /warnaserror 编译运行本测试，全部断言通过即证明门禁与边界契约成立。
using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;

namespace Kritika
{
internal static class L152_BatchDryRunTest
{
    static void Check(bool condition, string message)
    {
        if (!condition)
        {
            throw new InvalidOperationException("断言失败：" + message);
        }
    }

    static void ExpectThrows<TException>(Action action, string label) where TException : Exception
    {
        try
        {
            action();
        }
        catch (TException)
        {
            return;
        }
        throw new InvalidOperationException("预期抛出 " + typeof(TException).Name + "：" + label);
    }

    static void TestAllGreenBatchAndRollbackManifest()
    {
        string[] lines = new string[]
        {
            "# 补偿与倍率调整批次",
            "send_mail | owner=1001; title=停服补偿; message=发放金币与道具; gold=5000; item=Potion; qty=3 | 补偿1001",
            "edit_character | id=1002; level=65; gold=12000 | 修正1002",
            "rates | key=experience; value=2.0 | 双倍经验",
            "rates | key=gold; value=1.5 | 金币倍率",
            "ban | target_type=ACCOUNT; target_value=acc_bad_9; duration=3600; reason=外挂核查",
            "broadcast | message=补偿邮件已发放，请注意查收",
            "rollback | token=snap_20261230_01"
        };
        var items = GmBatchDryRunEngine.ParseBatchBookmarks(lines);
        Check(items.Count == 7, "all-green parsed item count");
        var report = GmBatchDryRunEngine.DryRunBatch("SUPER_ADMIN", "gm_alice", items);
        Check(report.CanCommit, "all-green batch must pass CanCommit");
        Check(report.TotalCount == 7 && report.ValidCount == 7 && report.ErrorCount == 0 && report.ConflictCount == 0,
            "all-green counters");
        Check(report.RollbackManifest.Count == 7, "rollback manifest entry for every valid item");
        Check(report.RollbackManifest[0].SuggestedRollbackAction == "recall_mail", "send_mail rollback");
        Check(report.RollbackManifest[1].SuggestedRollbackAction == "edit_character" && report.RollbackManifest[1].HighRisk,
            "edit_character rollback highRisk");
        Check(report.RollbackManifest[2].SuggestedRollbackAction == "rates", "rates rollback");
        Check(report.RollbackManifest[4].SuggestedRollbackAction == "unban", "ban rollback");
        Check(report.RollbackManifest[6].SuggestedRollbackAction == "backup_first" && report.RollbackManifest[6].HighRisk,
            "rollback action requires backup_first");
        Check(report.Items[0].TargetScope == "character:1001", "send_mail scope");
        Check(report.Items[2].TargetScope == "server:rates", "rates scope");
        Check(report.Items[4].TargetScope == "account:acc_bad_9", "ban scope");
        Check(report.Items[5].TargetScope == "server:broadcast", "broadcast scope");
        Check(report.Items[6].TargetScope == "server:snapshot", "rollback scope");

        int executed = GmBatchDryRunEngine.ExecuteWithGate(report, delegate(GmBatchDryRunItemResult _) { });
        Check(executed == 7, "ExecuteWithGate executes all 7 green items");

        string summary = GmBatchAuditExporter.FormatSummaryText(report);
        Check(summary.Contains("ALLOW") && summary.Contains("recall_mail"), "summary text contains gate & rollback");
        string json = GmBatchAuditExporter.FormatJson(report);
        Check(json.Contains("\"canCommit\":true") && json.Contains("\"rollbackManifest\":["), "json output valid");
        string d1 = GmBatchAuditExporter.ComputeReportDigest(report);
        string d2 = GmBatchAuditExporter.ComputeReportDigest(report);
        Check(d1.Length == 64 && d1 == d2, "deterministic SHA-256 report digest");
    }

    static void TestInvalidParamsAndPermissionsBlockWholeBatch()
    {
        string[] negativeQtyLines = new string[]
        {
            "broadcast | message=正常公告",
            "send_mail | owner=1001; title=异常; message=负数量测试; item=Potion; qty=-5"
        };
        var negReport = GmBatchDryRunEngine.DryRunBatch("GM_OPERATOR", "gm_bob",
            GmBatchDryRunEngine.ParseBatchBookmarks(negativeQtyLines));
        Check(!negReport.CanCommit && negReport.ErrorCount == 1, "negative qty blocks entire batch");
        int calls = 0;
        ExpectThrows<InvalidOperationException>(delegate
        {
            GmBatchDryRunEngine.ExecuteWithGate(negReport, delegate(GmBatchDryRunItemResult _) { calls++; });
        }, "negative qty hard gate");
        Check(calls == 0, "blocked batch must execute 0 items");

        string[] unknownAndInject = new string[]
        {
            "drop_all_data | target=1",
            "broadcast | message=hello; DROP TABLE users;--",
            "malformed_param_line | no_equals_token"
        };
        var badReport = GmBatchDryRunEngine.DryRunBatch("SUPER_ADMIN", "gm_bob",
            GmBatchDryRunEngine.ParseBatchBookmarks(unknownAndInject));
        Check(!badReport.CanCommit && badReport.ErrorCount == 3, "unknown/injection/malformed all rejected");

        var privItems = GmBatchDryRunEngine.ParseBatchBookmarks(new string[] { "rollback | token=tok_1" });
        var opReport = GmBatchDryRunEngine.DryRunBatch("GM_OPERATOR", "gm_bob", privItems);
        Check(!opReport.CanCommit && opReport.ErrorCount == 1, "GM_OPERATOR blocked from rollback");

        var viewerItems = GmBatchDryRunEngine.ParseBatchBookmarks(new string[] { "broadcast | message=hi" });
        var viewerReport = GmBatchDryRunEngine.DryRunBatch("VIEWER", "viewer_1", viewerItems);
        Check(!viewerReport.CanCommit && viewerReport.ErrorCount == 1, "VIEWER blocked from all writes");
    }

    static void TestSameTargetConflictsBlockWholeBatch()
    {
        string[] banUnban = new string[]
        {
            "ban | target_type=ACCOUNT; target_value=acc_777; duration=3600; reason=test",
            "unban | ban_id=99; target_type=ACCOUNT; target_value=acc_777"
        };
        var r1 = GmBatchDryRunEngine.DryRunBatch("GM_OPERATOR", "gm_bob",
            GmBatchDryRunEngine.ParseBatchBookmarks(banUnban));
        Check(!r1.CanCommit && r1.ConflictCount == 1 && r1.Conflicts[0].ConflictType == "MUTUAL_EXCLUSION",
            "ban + unban on same account must conflict");

        string[] dupEdit = new string[]
        {
            "edit_character | id=2001; gold=500",
            "edit_character | id=2001; level=70"
        };
        var r2 = GmBatchDryRunEngine.DryRunBatch("GM_OPERATOR", "gm_bob",
            GmBatchDryRunEngine.ParseBatchBookmarks(dupEdit));
        Check(!r2.CanCommit && r2.ConflictCount == 1 && r2.Conflicts[0].ConflictType == "DUPLICATE_WRITE",
            "duplicate edit_character on same character must conflict");

        string[] snapConflict = new string[]
        {
            "backup",
            "rollback | token=snap_99"
        };
        var r3 = GmBatchDryRunEngine.DryRunBatch("SUPER_ADMIN", "gm_root",
            GmBatchDryRunEngine.ParseBatchBookmarks(snapConflict));
        Check(!r3.CanCommit && r3.ConflictCount == 1 && r3.Conflicts[0].TargetScope == "server:snapshot",
            "backup + rollback must conflict on server:snapshot");
        ExpectThrows<InvalidOperationException>(delegate { GmBatchDryRunEngine.EnsureCanCommit(r3); },
            "conflicting batch rejected by hard gate");
    }

    static void TestEmptyBatchRejected()
    {
        var r1 = GmBatchDryRunEngine.DryRunBatch("SUPER_ADMIN", "gm_root", new List<GmBatchBookmarkItem>());
        Check(!r1.CanCommit && r1.TotalCount == 0, "empty batch rejected");
        ExpectThrows<InvalidOperationException>(delegate { GmBatchDryRunEngine.EnsureCanCommit(r1); },
            "empty batch hard gate");
        var r2 = GmBatchDryRunEngine.DryRunBatch("SUPER_ADMIN", "gm_root", null);
        Check(!r2.CanCommit, "null batch rejected");
    }

    static void TestOversizedBookmarkFileTruncationAndNullSafety()
    {
        var hugeRows = new List<string>();
        hugeRows.Add(null);
        hugeRows.Add("   ");
        for (int i = 0; i < 6000; i++)
        {
            hugeRows.Add(i < 4090 ? "not-a-valid-url-" + i : "http://127.0.0.1:" + (2000 + i) + "/");
        }
        var loaded = new List<string>();
        int scanned;
        int skipped = GmBookmarkStore.ReadRows(hugeRows, GmBookmarkStore.DefaultBookmarkLimit,
            GmBookmarkStore.DefaultMaxReadLines, NormalizeLocalUrl, loaded, out scanned);
        Check(scanned == GmBookmarkStore.DefaultMaxReadLines, "oversized bookmark file must stop at 4096 lines");
        Check(loaded.Count == 4, "valid rows before 4096 cap preserved");
        Check(skipped == 4092, "skipped malformed rows counted accurately");

        var manyValid = new List<string>();
        for (int i = 0; i < 50; i++)
        {
            manyValid.Add("http://127.0.0.1:" + (3000 + (i % 40)) + "/");
        }
        var capped = new List<string>();
        GmBookmarkStore.ReadRows(manyValid, GmBookmarkStore.DefaultBookmarkLimit,
            GmBookmarkStore.DefaultMaxReadLines, NormalizeLocalUrl, capped, out scanned);
        Check(capped.Count == 32, "unique bookmark cap stays 32");
    }

    static string NormalizeLocalUrl(string row)
    {
        Uri endpoint;
        if (!Uri.TryCreate(row.Trim(), UriKind.Absolute, out endpoint)
            || endpoint.Scheme != "http" || endpoint.Host != "127.0.0.1" || endpoint.Port < 1024)
        {
            throw new FormatException("invalid local url");
        }
        return endpoint.AbsoluteUri;
    }

    static void TestRelativePathWithoutParentDirWrite()
    {
        string tempDir = Path.Combine(Path.GetTempPath(), "l152_rel_" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(tempDir);
        string previousDir = Environment.CurrentDirectory;
        try
        {
            Environment.CurrentDirectory = tempDir;
            GmBookmarkStore.WriteRowsAtomic("servers.txt", new List<string> { "http://127.0.0.1:28080/" });
            GmBookmarkStore.WriteRowsAtomic("servers.txt", new List<string> { "http://127.0.0.1:28080/", "http://127.0.0.1:28081/" });
            string[] saved = File.ReadAllLines(Path.Combine(tempDir, "servers.txt"));
            Check(saved.Length == 2 && saved[1] == "http://127.0.0.1:28081/", "relative path atomic write & replace");
            Check(Directory.GetFiles(tempDir, "*.tmp").Length == 0, "no temp file leaked in relative write");

            var green = GmBatchDryRunEngine.DryRunBatch("GM_OPERATOR", "gm_rel",
                GmBatchDryRunEngine.ParseBatchBookmarks(new string[] { "broadcast | message=rel" }));
            string digest = GmBatchAuditExporter.ExportReportAtomic("audit_report.json", green);
            Check(digest.Length == 64 && File.Exists(Path.Combine(tempDir, "audit_report.json")),
                "relative path atomic audit export");
            Check(Directory.GetFiles(tempDir, "*.tmp").Length == 0, "no temp file leaked after audit export");
        }
        finally
        {
            Environment.CurrentDirectory = previousDir;
            if (Directory.Exists(tempDir))
            {
                Directory.Delete(tempDir, true);
            }
        }
    }

    static void TestZeroNetworkSideEffectByReflection()
    {
        Type[] types = new Type[]
        {
            typeof(GmBookmarkStore), typeof(GmCommandSchemaValidator),
            typeof(GmBatchDryRunEngine), typeof(GmBatchAuditExporter)
        };
        BindingFlags flags = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static | BindingFlags.Instance;
        for (int i = 0; i < types.Length; i++)
        {
            FieldInfo[] fields = types[i].GetFields(flags);
            for (int f = 0; f < fields.Length; f++)
            {
                string typeName = fields[f].FieldType.FullName ?? "";
                Check(!typeName.StartsWith("System.Net.", StringComparison.Ordinal)
                    && !typeName.Contains("Process") && !typeName.Contains("Connection"),
                    "zero network/process fields in " + types[i].Name);
            }
        }
    }

    static void TestOriginalSpecHardBounds()
    {
        string[] validMaxBounds = new string[]
        {
            "edit_character | id=3001; level=70; gold=999999999999; cash_point=999999999999",
            "send_mail | owner=3002; title=满堆叠测试; message=99个道具; item=Potion; qty=99; gold=999999999999; cash_point=999999999999",
            "rates | key=experience; value=0.1",
            "rates | key=drop; value=10.0",
            "ban | target_type=ACCOUNT; target_value=acc_max_ban; duration=31536000; reason=满一年封禁",
            "broadcast | message=" + new string('a', 300)
        };
        var okReport = GmBatchDryRunEngine.DryRunBatch("SUPER_ADMIN", "gm_bound",
            GmBatchDryRunEngine.ParseBatchBookmarks(validMaxBounds));
        Check(okReport.CanCommit && okReport.ValidCount == 6 && okReport.ErrorCount == 0,
            "original-spec exact max bounds must pass");

        string[] outOfBounds = new string[]
        {
            "edit_character | id=3001; level=71",
            "send_mail | owner=3002; title=超堆叠; message=100个道具; item=Potion; qty=100",
            "edit_character | id=3003; gold=1000000000000",
            "edit_character | id=3004; cash_point=1000000000000",
            "rates | key=experience; value=0.05",
            "rates | key=drop; value=10.5",
            "ban | target_type=ACCOUNT; target_value=acc_over_ban; duration=31536001; reason=超一年封禁",
            "broadcast | message=" + new string('b', 301)
        };
        var badReport = GmBatchDryRunEngine.DryRunBatch("SUPER_ADMIN", "gm_bound",
            GmBatchDryRunEngine.ParseBatchBookmarks(outOfBounds));
        Check(!badReport.CanCommit && badReport.ErrorCount == 8 && badReport.ValidCount == 0,
            "all 8 out-of-bounds items must be blocked");
        Check(badReport.Items[0].Errors[0].Contains("level") && badReport.Items[0].Errors[0].Contains("70"),
            "level=71 error names field and max bound");
        Check(badReport.Items[1].Errors[0].Contains("qty") && badReport.Items[1].Errors[0].Contains("99"),
            "qty=100 error names field and max bound");
    }

    static void TestUnknownParameterKeysBlocked()
    {
        string[] unknownKeyLines = new string[]
        {
            "edit_character | id=4001; level=50; admin_override=1",
            "broadcast | message=hi; extra_sql=x",
            "send_mail | owner=4002; title=t; message=m; smuggled=1",
            "rates | key=experience; value=2.0; backdoor=true",
            "backup | unknown_opt=1"
        };
        var report = GmBatchDryRunEngine.DryRunBatch("SUPER_ADMIN", "gm_sec",
            GmBatchDryRunEngine.ParseBatchBookmarks(unknownKeyLines));
        Check(!report.CanCommit && report.ErrorCount == 5 && report.ValidCount == 0,
            "all 5 unknown parameter key items must be blocked");
        Check(report.Items[0].Errors[0].Contains("admin_override"), "admin_override reported");
        Check(report.Items[1].Errors[0].Contains("extra_sql"), "extra_sql reported");
        ExpectThrows<InvalidOperationException>(delegate { GmBatchDryRunEngine.EnsureCanCommit(report); },
            "unknown parameter keys must block CanCommit");
    }

    static void Main()
    {
        TestAllGreenBatchAndRollbackManifest();
        TestInvalidParamsAndPermissionsBlockWholeBatch();
        TestSameTargetConflictsBlockWholeBatch();
        TestEmptyBatchRejected();
        TestOversizedBookmarkFileTruncationAndNullSafety();
        TestRelativePathWithoutParentDirWrite();
        TestZeroNetworkSideEffectByReflection();
        TestOriginalSpecHardBounds();
        TestUnknownParameterKeysBlocked();
        Console.WriteLine("L152_BatchDryRunTest: ALL 9 SCENARIOS PASSED (zero network side effects)");
    }
}
}
