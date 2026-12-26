// 【模块职责】提供 Java 回归调用的独立 C# 传输夹具。
// 【上游入口与下游输出】从 stdin 取请求配置，以独立 /main 编译并与 KritikaGM.cs 复用传输代码。
// 【线程模型与不变量】只用指明的隔离本机服务，不接远端、无需真凭据。
// 【安全修改指南（供人类与轻量 AI 阅读）】修改传输输入后须重建隔离测试入口，保留 stdin 和回环约束。
// Compile separately with /main:Kritika.IsolatedTransport and the same KritikaGM.cs.
// Input is provided by the Java regression process on stdin. No remote host or real credentials.
using System;
using System.Collections;
using System.IO;
using System.Net;
using Json = System.Collections.Generic.Dictionary<string, object>;
namespace Kritika
{
internal static class IsolatedTransport
{
    static void Check(bool ok, string context)
    {
        if (!ok)
        {
            throw new InvalidDataException(context);
        }
    }
    [STAThread]
    static void Main(string[] args)
    {
        if (args.Length == 2 && args[0] == "--local-bookmarks")
        {
            string root = Path.GetFullPath(args[1]);
            if (!Directory.Exists(root) || Directory.GetFileSystemEntries(root).Length != 0)
            {
                throw new InvalidDataException("new empty private bookmark directory required");
            }
            try
            {
                GMApp.CheckBookmarks(root);
            }
            catch (InvalidDataException failure)
            {
                Console.Error.WriteLine(failure.Message);
                Environment.ExitCode = 3;
            }
            return;
        }
        LiveTransport();
    }

    static void CheckReadOnlyViews(GMApp.Connection client)
    {
        string[] names = { "live",  "players", "characters", "fairplay", "tuning",
                           "world", "backups", "audit",      "patches" };
        foreach (string name in names)
        {
            var data = client.Call("view?view=" + name, null);
            Check(data["rows"] is IEnumerable, name);
            foreach (Json row in (IEnumerable)data["rows"])
            {
                Check(row.Count > 0, name);
            }
        }
        var seal = client.Call("view?view=backups", null);
        int verified = 0;
        foreach (Json row in (IEnumerable)seal["rows"])
        {
            var dry = client.Call("view?view=inspect&manifest=" + Uri.EscapeDataString((string)row["manifest"]),
                                  null);
            foreach (Json proof in (IEnumerable)dry["rows"])
            {
                Check((bool)proof["payloadVerified"] && ((string)proof["sha256"]).Length == 64,
                      "snapshot content");
                verified++;
            }
        }
        Check(verified == 1, "fixture snapshot");
        var eventRequest = client.Request("events");
        client.Stream = eventRequest;
        using (var response = eventRequest.GetResponse())
        {
            using (var lines = new StreamReader(response.GetResponseStream()))
            {
                string eventLine;
                int count = 0;
                while (count < 2 && (eventLine = lines.ReadLine()) != null)
                {
                    if (!eventLine.StartsWith("data: ", StringComparison.Ordinal))
                    {
                        continue;
                    }

                    Check(eventLine.Contains("online") && eventLine.Contains("heapMiB"), "SSE fields");
                    count++;
                }
                Check(count == 2, "SSE updates");
            }
        }

        client.Stream = null;
    }

    static void LiveTransport()
    {
        var root = new Uri(Console.ReadLine());
        Check(root.Host == "127.0.0.1" && root.Port >= 1024 && root.Scheme == "http" &&
                  root.PathAndQuery == "/" && root.UserInfo == "" && root.Fragment == "",
              "local QA required");
        var client = new GMApp.Connection(root);
        var session = client.Call("login", "user=admin&password=" + Uri.EscapeDataString(Console.ReadLine()));
        client.Role = (string)session["role"];
        client.Csrf = (string)session["csrf"];
        client.Mode = (string)session["mode"];
        Check(client.Role == "SUPER_ADMIN" && client.Practice, "isolated fixture required");
        CheckReadOnlyViews(client);
        int rev = 0;
        Func<string, Json> edit = delegate(string operation)
        {
            var receipt = client.Call("lab", "revision=" + rev + "&owner=1&action=" + operation);
            Check(Convert.ToInt32(receipt["revision"]) == ++rev, "receipt sequence");
            return receipt;
        };
        string digest = (string)edit("save")["digest"];
        var actor = (Json)((IList)edit("edit&level=45&gold=4578&points=90&vip=4&fatigue=72")["players"])[0];
        Check(Convert.ToInt32(actor["level"]) == 45 && Convert.ToInt32(actor["gold"]) == 4578, "counts");
        var reward = (Json)((IList)edit("mail&item=Potion&qty=9")["mail"])[0];
        Check(Convert.ToInt32(reward["quantity"]) == 9, "quantity");
        var recall = (Json)((IList)edit("recall&mail=" + reward["id"])["mail"])[0];
        Check(Convert.ToInt32(recall["deleted"]) == 1, "recall");
        var muted = (Json)((IList)edit("mute&seconds=90")["players"])[0];
        Check(Convert.ToInt64(muted["mute_until"]) > 0, "duration");
        Check((string)edit("restore&point=" + digest)["digest"] == digest, "save roundtrip");
        client.Call("logout", "");
        Console.WriteLine(
            "{\"host\":\"Mono 6.12, no GUI\",\"views\":9,\"auth\":true,\"SSE\":2," +
            "\"isolatedRevisions\":6,\"restoreVerified\":true,\"fullChunkAudit\":true,\"logout\":true}");
    }
}
internal sealed partial class GMApp
{
    // Only compiled into the existing isolated test entry; the normal user file is never opened.
    GMApp(string privateFile)
    {
        bookmarks = privateFile;
        Controls.Add(CreateConnectionBar());
    }

    void ClickBookmark(string address)
    {
        server.Text = address;
        var bar = (System.Windows.Forms.FlowLayoutPanel)Controls[0];
        foreach (System.Windows.Forms.Control component in bar.Controls)
        {
            if (component.Text == "收藏地址")
            {
                var press = typeof(System.Windows.Forms.Button).GetMethod("OnClick",
                    System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic);
                press.Invoke(component, new object[] { EventArgs.Empty });
                return;
            }
        }
        throw new InvalidDataException("bookmark control not bound");
    }

    static string LocalBookmark(int port)
    {
        return "http://127.0.0.1:" + port + "/";
    }

    internal static void CheckBookmarks(string folder)
    {
        var failures = new System.Collections.Generic.List<string>();
        CheckBookmarkCase(CheckBookmarkLoading, folder, failures);
        CheckBookmarkCase(CheckBookmarkPersistence, folder, failures);
        CheckBookmarkCase(CheckBookmarkLimit, folder, failures);
        CheckBookmarkCase(CheckFirstBookmark, folder, failures);
        ConfirmBookmark(Directory.GetFiles(folder, "*.tmp").Length == 0, "staged bookmark file leaked");
        if (failures.Count != 0)
        {
            throw new InvalidDataException(String.Join("; ", failures.ToArray()));
        }
        Console.WriteLine("bookmark repair: later rows, duplicates, "
            + "exclusive failure, retry, reopen, 32 cap, first write");
    }

    static void CheckBookmarkCase(Action<string> example, string folder,
                                  System.Collections.Generic.List<string> failures)
    {
        try
        {
            example(folder);
        }
        catch (InvalidDataException error)
        {
            failures.Add(error.Message);
        }
    }

    static void CheckBookmarkLoading(string folder)
    {
        string file = Path.Combine(folder, "loading.txt");
        File.WriteAllLines(file, new string[] { LocalBookmark(2101), "not an address", LocalBookmark(2102),
                                                LocalBookmark(2101) });
        using (var app = new GMApp(file))
        {
            ConfirmBookmark(app.server.Items.Count == 2 && app.server.Items.Contains(LocalBookmark(2102)),
                "bad row hid a later valid bookmark");
        }
    }

    static void CheckBookmarkPersistence(string folder)
    {
        string file = Path.Combine(folder, "persistence.txt");
        File.WriteAllLines(file, new string[] { LocalBookmark(2101), LocalBookmark(2102) });
        using (var app = new GMApp(file))
        {
            string previous = File.ReadAllText(file);
            using (File.Open(file, FileMode.Open, FileAccess.Read, FileShare.Read))
            {
                app.ClickBookmark(LocalBookmark(2103));
            }
            bool unchanged = !app.server.Items.Contains(LocalBookmark(2103)) && File.ReadAllText(file) == previous;
            ConfirmBookmark(unchanged,
                "failed disk write changed the dropdown or the original file");
            app.ClickBookmark(LocalBookmark(2103));
            ConfirmBookmark(app.server.Items.Count == 3 && File.ReadAllLines(file).Length == 3, "retry not saved");
        }
        using (var reopened = new GMApp(file))
        {
            ConfirmBookmark(reopened.server.Items.Count == 3
                && reopened.server.Items.Contains(LocalBookmark(2103)),
                "saved address missing after reopen");
        }
    }

    static void CheckBookmarkLimit(string folder)
    {
        string file = Path.Combine(folder, "full.txt");
        var full = new string[32];
        for (int index = 0; index < full.Length; ++index)
        {
            full[index] = LocalBookmark(3000 + index);
        }
        File.WriteAllLines(file, full);
        using (var app = new GMApp(file))
        {
            string original = File.ReadAllText(file);
            app.ClickBookmark(LocalBookmark(4500));
            ConfirmBookmark(app.server.Items.Count == 32 && app.info.Text.Contains("未保存")
                && original == File.ReadAllText(file), "full list announced a write");
        }
    }

    static void CheckFirstBookmark(string folder)
    {
        string file = Path.Combine(folder, "first.txt");
        using (var fresh = new GMApp(file))
        {
            fresh.ClickBookmark(LocalBookmark(5100));
            ConfirmBookmark(fresh.server.Items.Count == 1 && File.ReadAllLines(file)[0] == LocalBookmark(5100),
                "first write did not publish the address");
        }
    }

    static void ConfirmBookmark(bool ok, string failure)
    {
        if (!ok)
        {
            throw new InvalidDataException(failure);
        }
    }
}
}
