// 【模块职责】验证 GmBatchAuditExporter 的 SHA-256 哈希链导出、单字节篡改检出、恶意路径拦截与原子落盘。
// 【上游入口与下游输出】独立编译运行 /main:Kritika.L152AuditSnapshotChainTest，仅在临时目录写夹具文件，不触碰生产数据。
// 【线程模型与不变量】顺序执行隔离自测，测试结束自动清理临时目录；不访问网络或 GUI，不依赖第三方包。
// 【安全修改指南（供人类与轻量 AI 阅读）】新增审计字段或路径规则后须同步补充正反例，不得放宽篡改检出与路径边界断言。
using System;
using System.Collections.Generic;
using System.IO;
using System.Text;

namespace Kritika
{
internal static class L152AuditSnapshotChainTest
{
    private static readonly DateTime FixedUtc = new DateTime(2026, 12, 30, 18, 30, 45, 123, DateTimeKind.Utc);

    private static void Check(bool condition, string label)
    {
        if (!condition)
        {
            throw new InvalidOperationException("Check failed: " + label);
        }
    }

    private static void ExpectThrows<TException>(Action action, string label) where TException : Exception
    {
        try
        {
            action();
        }
        catch (TException)
        {
            return;
        }
        throw new InvalidOperationException("Expected " + typeof(TException).Name + " for: " + label);
    }

    private static List<GmAuditEntryInput> BuildSampleInputs()
    {
        var p1 = new Dictionary<string, string>(StringComparer.Ordinal);
        p1["zeta"] = "100";
        p1["alpha"] = "gold_mail";
        p1["note"] = "line1\nline2\"quoted\"";

        var p2 = new Dictionary<string, string>(StringComparer.Ordinal);
        p2["rate"] = "1.50";
        p2["channel"] = "all";

        var p3 = new Dictionary<string, string>(StringComparer.Ordinal);
        p3["bookmark"] = "http://127.0.0.1:28080/";
        p3["mode"] = "dry_run";

        return new List<GmAuditEntryInput>
        {
            new GmAuditEntryInput
            {
                Action = "mail.grant",
                TargetScope = "char:1001",
                Valid = true,
                Conflict = false,
                Parameters = p1
            },
            new GmAuditEntryInput
            {
                Action = "tuning.update",
                TargetScope = "realm:global",
                Valid = true,
                Conflict = false,
                Parameters = p2
            },
            new GmAuditEntryInput
            {
                Action = "bookmark.preview",
                TargetScope = "local:gm",
                Valid = true,
                Conflict = true,
                Parameters = p3
            }
        };
    }

    private static GmAuditSnapshot CreateSampleSnapshot()
    {
        return GmBatchAuditExporter.CreateSnapshot(
            "batch-20261230-001",
            FixedUtc,
            "gm_alice",
            "SUPER_ADMIN",
            true,
            true,
            BuildSampleInputs());
    }

    private static void TestValidChainAndDeterminism()
    {
        GmAuditSnapshot snap = CreateSampleSnapshot();
        Check(snap.SchemaVersion == "1.0", "schema_version");
        Check(snap.ExportedUtc == "2026-12-30T18:30:45.123Z", "exported_utc strict format");
        Check(snap.GenesisSha256.Length == 64, "genesis length");
        Check(snap.Entries.Count == 3, "entry count");
        Check(snap.Entries[0].PrevSha256 == GmBatchAuditExporter.GenesisSha256, "first prev is genesis");
        Check(snap.Entries[1].PrevSha256 == snap.Entries[0].EntrySha256, "second prev links first");
        Check(snap.Entries[2].PrevSha256 == snap.Entries[1].EntrySha256, "third prev links second");
        Check(snap.HeadSha256 == snap.Entries[2].EntrySha256, "head matches last entry");

        GmAuditVerificationResult ok = GmBatchAuditExporter.VerifyAuditChain(snap);
        Check(ok.IsValid && ok.MismatchEntryIndex == -1, "valid chain verifies");

        var d1 = new Dictionary<string, string>(StringComparer.Ordinal);
        d1["b"] = "2";
        d1["a"] = "1";
        d1["c"] = "3";
        var d2 = new Dictionary<string, string>(StringComparer.Ordinal);
        d2["c"] = "3";
        d2["a"] = "1";
        d2["b"] = "2";
        Check(
            GmBatchAuditExporter.ComputeParamsSha256(d1) == GmBatchAuditExporter.ComputeParamsSha256(d2),
            "params_sha256 invariant to insertion order");

        GmAuditSnapshot empty = GmBatchAuditExporter.CreateSnapshot(
            "batch-empty", FixedUtc, "gm_alice", "AUDITOR", true, false, new List<GmAuditEntryInput>());
        Check(empty.HeadSha256 == GmBatchAuditExporter.GenesisSha256, "empty snapshot head is genesis");
        Check(GmBatchAuditExporter.VerifyAuditChain(empty).IsValid, "empty snapshot verifies");
    }

    private static void TestSingleByteTamperDetection()
    {
        GmAuditSnapshot tamperParam = CreateSampleSnapshot();
        tamperParam.Entries[1].Params["rate"] = "1.51";
        GmAuditVerificationResult r1 = GmBatchAuditExporter.VerifyAuditChain(tamperParam);
        Check(!r1.IsValid && r1.MismatchEntryIndex == 1 && r1.MismatchField == "params_sha256", "tamper param");

        GmAuditSnapshot tamperOperator = CreateSampleSnapshot();
        tamperOperator.OperatorId = "gm_alicf";
        GmAuditVerificationResult r2 = GmBatchAuditExporter.VerifyAuditChain(tamperOperator);
        Check(!r2.IsValid && r2.MismatchEntryIndex == 0 && r2.MismatchField == "entry_sha256", "tamper operator");

        GmAuditSnapshot tamperUtcShift = CreateSampleSnapshot();
        tamperUtcShift.ExportedUtc = "2026-12-30T18:30:45.124Z";
        GmAuditVerificationResult r3 = GmBatchAuditExporter.VerifyAuditChain(tamperUtcShift);
        Check(!r3.IsValid && r3.MismatchEntryIndex == 0 && r3.MismatchField == "entry_sha256", "tamper utc 1ms");

        GmAuditSnapshot tamperUtcFormat = CreateSampleSnapshot();
        tamperUtcFormat.ExportedUtc = "2026-12-30 18:30:45.123Z";
        GmAuditVerificationResult r4 = GmBatchAuditExporter.VerifyAuditChain(tamperUtcFormat);
        Check(!r4.IsValid && r4.MismatchField == "exported_utc", "tamper utc format");

        GmAuditSnapshot tamperPrev = CreateSampleSnapshot();
        string oldPrev = tamperPrev.Entries[2].PrevSha256;
        tamperPrev.Entries[2].PrevSha256 = (oldPrev[0] == 'a' ? "b" : "a") + oldPrev.Substring(1);
        GmAuditVerificationResult r5 = GmBatchAuditExporter.VerifyAuditChain(tamperPrev);
        Check(!r5.IsValid && r5.MismatchEntryIndex == 2 && r5.MismatchField == "prev_sha256", "tamper prev_sha256");

        GmAuditSnapshot tamperHead = CreateSampleSnapshot();
        string oldHead = tamperHead.HeadSha256;
        tamperHead.HeadSha256 = (oldHead[0] == 'a' ? "b" : "a") + oldHead.Substring(1);
        GmAuditVerificationResult r6 = GmBatchAuditExporter.VerifyAuditChain(tamperHead);
        Check(!r6.IsValid && r6.MismatchField == "head_sha256", "tamper head_sha256");
    }

    private static void TestDeletionAndReorderDetection()
    {
        GmAuditSnapshot delMiddle = CreateSampleSnapshot();
        delMiddle.Entries.RemoveAt(1);
        GmAuditVerificationResult rMid = GmBatchAuditExporter.VerifyAuditChain(delMiddle);
        Check(!rMid.IsValid && rMid.MismatchEntryIndex == 1 && rMid.MismatchField == "seq", "delete middle row");

        GmAuditSnapshot delFirst = CreateSampleSnapshot();
        delFirst.Entries.RemoveAt(0);
        GmAuditVerificationResult rFirst = GmBatchAuditExporter.VerifyAuditChain(delFirst);
        Check(!rFirst.IsValid && rFirst.MismatchEntryIndex == 0 && rFirst.MismatchField == "seq", "delete first row");

        GmAuditSnapshot delLast = CreateSampleSnapshot();
        delLast.Entries.RemoveAt(2);
        GmAuditVerificationResult rLast = GmBatchAuditExporter.VerifyAuditChain(delLast);
        Check(!rLast.IsValid && rLast.MismatchField == "head_sha256", "delete last row");

        GmAuditSnapshot swapped = CreateSampleSnapshot();
        GmAuditEntry first = swapped.Entries[0];
        swapped.Entries[0] = swapped.Entries[1];
        swapped.Entries[1] = first;
        GmAuditVerificationResult rSwap = GmBatchAuditExporter.VerifyAuditChain(swapped);
        Check(!rSwap.IsValid && rSwap.MismatchEntryIndex == 0 && rSwap.MismatchField == "seq", "swap rows");

        swapped.Entries[0].Seq = 1;
        swapped.Entries[1].Seq = 2;
        GmAuditVerificationResult rSwapRenumbered = GmBatchAuditExporter.VerifyAuditChain(swapped);
        Check(!rSwapRenumbered.IsValid && rSwapRenumbered.MismatchEntryIndex == 0 &&
            rSwapRenumbered.MismatchField == "prev_sha256", "swap rows renumbered");
    }

    private static void TestSensitiveParameterGuard()
    {
        string[] forbidden = { "password", "admin_passwd", "session_token", "api_key", "client_secret", "credential" };
        for (int i = 0; i < forbidden.Length; i++)
        {
            string key = forbidden[i];
            var badParams = new Dictionary<string, string>(StringComparer.Ordinal);
            badParams[key] = "plain-secret-value";
            var inputs = new List<GmAuditEntryInput>
            {
                new GmAuditEntryInput
                {
                    Action = "auth.test",
                    TargetScope = "local",
                    Valid = true,
                    Conflict = false,
                    Parameters = badParams
                }
            };
            ExpectThrows<ArgumentException>(delegate
            {
                GmBatchAuditExporter.CreateSnapshot("b1", FixedUtc, "gm", "ADMIN", true, false, inputs);
            }, "sensitive key " + key);
        }
    }

    private static void TestMaliciousPathRejection(string baseDir)
    {
        string parentEscape = Path.Combine(Path.GetDirectoryName(baseDir), "outside.json");
        string prefixCollision = baseDir + "_evil" + Path.DirectorySeparatorChar + "audit.json";
        string[] badPaths =
        {
            "",
            "   ",
            "bad\0name.json",
            "bad\nname.json",
            "bad\tname.json",
            "../escape.json",
            "sub/../../escape.json",
            "..\\escape.json",
            "sub\\..\\..\\escape.json",
            "\\\\server\\share\\audit.json",
            "//server/share/audit.json",
            "CON",
            "con.json",
            "NUL.txt",
            "PRN",
            "AUX.audit",
            "sub/COM1.json",
            "sub\\LPT9.json",
            "nested/audit.json:stream",
            parentEscape,
            prefixCollision,
            "."
        };

        for (int i = 0; i < badPaths.Length; i++)
        {
            string candidate = badPaths[i];
            ExpectThrows<ArgumentException>(delegate
            {
                GmBatchAuditExporter.ValidateExportPath(baseDir, candidate);
            }, "reject path: " + candidate);
        }
    }

    private static void TestAtomicWriteAndOverwrite(string baseDir)
    {
        GmAuditSnapshot snap1 = CreateSampleSnapshot();
        string targetRel = Path.Combine("2026", "audit_batch_001.json");
        string writtenPath = GmBatchAuditExporter.ExportSnapshotToFile(snap1, baseDir, targetRel);
        Check(File.Exists(writtenPath), "exported file exists");

        string folder = Path.GetDirectoryName(writtenPath);
        string[] leftovers1 = Directory.GetFiles(folder, "*.tmp");
        Check(leftovers1.Length == 0, "no leftover tmp after initial write");

        byte[] rawBytes = File.ReadAllBytes(writtenPath);
        Check(!(rawBytes.Length >= 3 && rawBytes[0] == 0xEF && rawBytes[1] == 0xBB && rawBytes[2] == 0xBF),
            "utf8 without bom");
        string diskJson1 = Encoding.UTF8.GetString(rawBytes);
        string expectedJson1 = GmBatchAuditExporter.SerializeSnapshot(snap1);
        Check(diskJson1 == expectedJson1, "disk json matches canonical serializer");
        Check(diskJson1.IndexOf("\"schema_version\":\"1.0\"", StringComparison.Ordinal) >= 0, "has schema_version");
        Check(diskJson1.IndexOf("\"head_sha256\":\"" + snap1.HeadSha256 + "\"", StringComparison.Ordinal) >= 0,
            "has head_sha256");

        GmAuditSnapshot snap2 = GmBatchAuditExporter.CreateSnapshot(
            "batch-20261230-002", FixedUtc.AddSeconds(5), "gm_bob", "ADMIN", false, true, BuildSampleInputs());
        string overwrittenPath = GmBatchAuditExporter.ExportSnapshotToFile(snap2, baseDir, targetRel);
        Check(overwrittenPath == writtenPath, "overwrite same path");

        string[] leftovers2 = Directory.GetFiles(folder, "*.tmp");
        Check(leftovers2.Length == 0, "no leftover tmp after atomic replace");
        string diskJson2 = File.ReadAllText(overwrittenPath, new UTF8Encoding(false));
        Check(diskJson2 == GmBatchAuditExporter.SerializeSnapshot(snap2), "atomic replace updated content");
    }

    private static void Main()
    {
        string tempRoot = Path.Combine(Path.GetTempPath(), "kritika_l152_audit_" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(tempRoot);
        try
        {
            TestValidChainAndDeterminism();
            TestSingleByteTamperDetection();
            TestDeletionAndReorderDetection();
            TestSensitiveParameterGuard();
            TestMaliciousPathRejection(tempRoot);
            TestAtomicWriteAndOverwrite(tempRoot);
            Console.WriteLine("L152_AuditSnapshotChainTest: ALL PASSED");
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
