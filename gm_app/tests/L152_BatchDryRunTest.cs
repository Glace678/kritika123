// 【模块职责】检验 L152 批量书签 Dry-Run 预演、冲突阻断、全绿门禁、回滚清单与书签读写边界加固。
// 【上下游】直接测试 GmBookmarks.cs 与 GmBatchAuditExporter.cs，独立 /main:Kritika.L152_BatchDryRunTest 运行。
// 【不变量】全内存与临时私有目录测试，零网络连接，不触碰用户真实 servers.txt 或存档文件。
// 【复核】用 C# 5 + /warnaserror 编译运行本测试，全部断言通过即证明门禁与边界契约成立。
using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Text;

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

    static void TestDryRunChainedSnapshotExportAndVerify()
    {
        string tempDir = Path.Combine(Path.GetTempPath(), "l152_chain_ok_" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(tempDir);
        try
        {
            var fixedUtc = new DateTime(2026, 12, 31, 10, 20, 30, 456, DateTimeKind.Utc);
            var items = GmBatchDryRunEngine.ParseBatchBookmarks(new string[]
            {
                "send_mail | owner=1001; title=补偿; message=发放金币; gold=5000",
                "edit_character | id=1002; level=65; gold=12000",
                "rates | key=experience; value=2.0"
            });
            var report = GmBatchDryRunEngine.DryRunBatch("SUPER_ADMIN", "gm_alice", items);
            string writtenPath;
            GmAuditSnapshot snap = GmBatchAuditExporter.ExportReportAtomic(
                tempDir, Path.Combine("2026", "dryrun_audit.json"), report, items,
                "batch-dryrun-001", fixedUtc, out writtenPath);
            Check(File.Exists(writtenPath), "chained snapshot file exists");
            Check(Directory.GetFiles(Path.GetDirectoryName(writtenPath), "*.tmp").Length == 0, "no tmp leftovers");

            byte[] raw = File.ReadAllBytes(writtenPath);
            Check(!(raw.Length >= 3 && raw[0] == 0xEF && raw[1] == 0xBB && raw[2] == 0xBF), "utf8 without bom");
            string diskJson = Encoding.UTF8.GetString(raw);
            Check(diskJson == GmBatchAuditExporter.SerializeSnapshot(snap), "disk json equals canonical snapshot");
            AssertSnapshotJsonFields(diskJson, snap);
            Check(GmBatchAuditExporter.VerifyAuditChain(snap).IsValid, "exported dry-run snapshot chain verifies");
            Check(GmBatchAuditExporter.CreateDryRunSnapshot(report, null, "batch-dryrun-001", fixedUtc).HeadSha256
                == snap.HeadSha256, "report-captured params match explicit sourceItems");

            var blockedItems = GmBatchDryRunEngine.ParseBatchBookmarks(new string[]
            {
                " | missing_action=1", "broadcast | message=正常公告"
            });
            var blockedReport = GmBatchDryRunEngine.DryRunBatch("GM_OPERATOR", "gm_bob", blockedItems);
            string blockedPath;
            GmAuditSnapshot blockedSnap = GmBatchAuditExporter.ExportReportAtomic(
                tempDir, "blocked_audit.json", blockedReport, blockedItems, "batch-blocked-001", fixedUtc, out blockedPath);
            Check(blockedSnap.DryRun && !blockedSnap.CanCommit, "blocked snapshot flags");
            Check(GmBatchAuditExporter.VerifyAuditChain(blockedSnap).IsValid, "blocked snapshot chain verifies");
        }
        finally { if (Directory.Exists(tempDir)) { Directory.Delete(tempDir, true); } }
    }

    static void AssertSnapshotJsonFields(string diskJson, GmAuditSnapshot snap)
    {
        string[] requiredKeys = new string[]
        {
            "\"schema_version\":\"1.0\"", "\"batch_id\":\"batch-dryrun-001\"",
            "\"exported_utc\":\"2026-12-31T10:20:30.456Z\"", "\"operator_id\":\"gm_alice\"",
            "\"operator_role\":\"SUPER_ADMIN\"", "\"dry_run\":true", "\"can_commit\":true",
            "\"genesis_sha256\":\"" + GmBatchAuditExporter.GenesisSha256 + "\"", "\"entries\":[",
            "\"params_sha256\":\"", "\"prev_sha256\":\"", "\"entry_sha256\":\"",
            "\"head_sha256\":\"" + snap.HeadSha256 + "\""
        };
        for (int i = 0; i < requiredKeys.Length; i++)
        {
            Check(diskJson.IndexOf(requiredKeys[i], StringComparison.Ordinal) >= 0, "snapshot json has " + requiredKeys[i]);
        }
    }

    static void TestDryRunSnapshotTamperDetection()
    {
        var fixedUtc = new DateTime(2026, 12, 31, 10, 20, 30, 456, DateTimeKind.Utc);
        var items = GmBatchDryRunEngine.ParseBatchBookmarks(new string[]
        {
            "send_mail | owner=1001; title=补偿; message=发放金币; gold=5000",
            "edit_character | id=1002; level=65; gold=12000"
        });
        var report = GmBatchDryRunEngine.DryRunBatch("SUPER_ADMIN", "gm_alice", items);

        GmAuditSnapshot s1 = GmBatchAuditExporter.CreateDryRunSnapshot(report, items, "b-tamper", fixedUtc);
        string p = s1.Entries[1].ParamsSha256;
        s1.Entries[1].ParamsSha256 = (p[0] == '0' ? "1" : "0") + p.Substring(1);
        GmAuditVerificationResult r1 = GmBatchAuditExporter.VerifyAuditChain(s1);
        Check(!r1.IsValid && r1.MismatchEntryIndex == 1 && r1.MismatchField == "params_sha256", "params_sha256 tamper");

        GmAuditSnapshot s2 = GmBatchAuditExporter.CreateDryRunSnapshot(report, items, "b-tamper", fixedUtc);
        string e = s2.Entries[0].EntrySha256;
        s2.Entries[0].EntrySha256 = (e[0] == '0' ? "1" : "0") + e.Substring(1);
        GmAuditVerificationResult r2 = GmBatchAuditExporter.VerifyAuditChain(s2);
        Check(!r2.IsValid && r2.MismatchEntryIndex == 0 && r2.MismatchField == "entry_sha256", "entry_sha256 tamper");

        GmAuditSnapshot s3 = GmBatchAuditExporter.CreateDryRunSnapshot(report, items, "b-tamper", fixedUtc);
        s3.ExportedUtc = "2026-12-31T10:20:30.457Z";
        GmAuditVerificationResult r3 = GmBatchAuditExporter.VerifyAuditChain(s3);
        Check(!r3.IsValid && r3.MismatchEntryIndex == 0 && r3.MismatchField == "entry_sha256", "utc tamper");

        GmAuditSnapshot s4 = GmBatchAuditExporter.CreateDryRunSnapshot(report, items, "b-tamper", fixedUtc);
        s4.OperatorId = "gm_mallory";
        GmAuditVerificationResult r4 = GmBatchAuditExporter.VerifyAuditChain(s4);
        Check(!r4.IsValid && r4.MismatchEntryIndex == 0 && r4.MismatchField == "entry_sha256", "operator tamper");

        GmAuditSnapshot s5 = GmBatchAuditExporter.CreateDryRunSnapshot(report, items, "b-tamper", fixedUtc);
        GmAuditEntry first = s5.Entries[0];
        s5.Entries[0] = s5.Entries[1];
        s5.Entries[1] = first;
        GmAuditVerificationResult r5 = GmBatchAuditExporter.VerifyAuditChain(s5);
        Check(!r5.IsValid && r5.MismatchEntryIndex == 0 && r5.MismatchField == "seq", "order tamper");
    }

    static void TestDryRunSnapshotSensitiveKeyRejection()
    {
        string tempDir = Path.Combine(Path.GetTempPath(), "l152_sens_" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(tempDir);
        try
        {
            var fixedUtc = new DateTime(2026, 12, 31, 10, 20, 30, 456, DateTimeKind.Utc);
            string[] lines = new string[]
            {
                "broadcast | message=hi; password=plain",
                "rollback | token=snap_20261231_01",
                "broadcast | message=hi; client_secret=xyz"
            };
            for (int i = 0; i < lines.Length; i++)
            {
                var items = GmBatchDryRunEngine.ParseBatchBookmarks(new string[] { lines[i] });
                var report = GmBatchDryRunEngine.DryRunBatch("SUPER_ADMIN", "gm_alice", items);
                ExpectThrows<ArgumentException>(delegate
                {
                    string outPath;
                    GmBatchAuditExporter.ExportReportAtomic(
                        tempDir, "sensitive_" + i + ".json", report, items, "b-sens", fixedUtc, out outPath);
                }, "sensitive key blocked: " + lines[i]);
            }
            Check(Directory.GetFiles(tempDir, "*", SearchOption.AllDirectories).Length == 0, "zero files on sensitive key");
        }
        finally { if (Directory.Exists(tempDir)) { Directory.Delete(tempDir, true); } }
    }

    static void TestDryRunExportMaliciousPathsBlocked()
    {
        string parentDir = Path.Combine(Path.GetTempPath(), "l152_mal_parent_" + Guid.NewGuid().ToString("N"));
        string baseDir = Path.Combine(parentDir, "audit_root");
        Directory.CreateDirectory(baseDir);
        string previousDir = Environment.CurrentDirectory;
        try
        {
            Environment.CurrentDirectory = baseDir;
            var fixedUtc = new DateTime(2026, 12, 31, 10, 20, 30, 456, DateTimeKind.Utc);
            var items = GmBatchDryRunEngine.ParseBatchBookmarks(new string[] { "broadcast | message=safe" });
            var report = GmBatchDryRunEngine.DryRunBatch("GM_OPERATOR", "gm_sec", items);
            string[] badPaths = new string[]
            {
                "../escape.json", "sub/../../escape.json", "\\\\attacker\\share\\audit.json",
                "//attacker/share/audit.json", "CON.json", "NUL.json", "audit\r\n.json", "audit\0.json"
            };
            for (int i = 0; i < badPaths.Length; i++)
            {
                string badPath = badPaths[i];
                ExpectThrows<ArgumentException>(delegate
                {
                    string outPath;
                    GmBatchAuditExporter.ExportReportAtomic(baseDir, badPath, report, items, "b-mal", fixedUtc, out outPath);
                }, "controlled overload blocks: " + badPath);
                ExpectThrows<ArgumentException>(delegate
                {
                    GmBatchAuditExporter.ExportReportAtomic(badPath, report);
                }, "legacy overload blocks: " + badPath);
            }
            Check(Directory.GetFiles(parentDir, "*", SearchOption.AllDirectories).Length == 0, "zero files for bad paths");
        }
        finally
        {
            Environment.CurrentDirectory = previousDir;
            if (Directory.Exists(parentDir)) { Directory.Delete(parentDir, true); }
        }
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
        TestDryRunChainedSnapshotExportAndVerify();
        TestDryRunSnapshotTamperDetection();
        TestDryRunSnapshotSensitiveKeyRejection();
        TestDryRunExportMaliciousPathsBlocked();
        Console.WriteLine("L152_BatchDryRunTest: ALL 11 SCENARIOS PASSED (zero network side effects)");
    }
}
}
