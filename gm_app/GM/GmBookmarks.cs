// 【模块职责】读取并原子保存最多 32 个本机或内网服务器地址，不保存口令。
// 【上下游】GM 连接栏调用现有 ParseServer 规范化地址，结果回到同一个下拉框。
// 【不变量】单条旧记录格式错误不影响其余收藏；磁盘写入成功后才修改界面。
// 【复核】用 IsolatedTransport --local-bookmarks 在独立目录验证，不联系任何服务器。
using System;
using System.Collections.Generic;
using System.IO;

namespace Kritika
{
internal sealed partial class GMApp
{
    const int BookmarkLimit = 32;

    void LoadBookmarks()
    {
        if (!File.Exists(bookmarks))
        {
            return;
        }
        try
        {
            int skipped = ReadBookmarkRows(File.ReadLines(bookmarks));
            if (skipped > 0)
            {
                info.Text = "已跳过 " + skipped + " 条格式错误的地址，其余收藏已加载。";
            }
        }
        catch (IOException)
        {
            info.Text = "收藏文件读取失败，仍可直接输入服务器地址。";
        }
        catch (UnauthorizedAccessException)
        {
            info.Text = "没有读取收藏文件的权限，仍可直接输入服务器地址。";
        }
    }

    int ReadBookmarkRows(IEnumerable<string> rows)
    {
        int skipped = 0;
        foreach (string row in rows)
        {
            if (server.Items.Count == BookmarkLimit)
            {
                break;
            }
            if (!AddValidBookmark(row))
            {
                skipped++;
            }
        }
        return skipped;
    }

    bool AddValidBookmark(string row)
    {
        string canonical;
        try
        {
            canonical = ParseServer(row).AbsoluteUri;
        }
        catch (FormatException)
        {
            return false;
        }
        if (!server.Items.Contains(canonical))
        {
            server.Items.Add(canonical);
        }
        return true;
    }

    void SaveBookmark()
    {
        try
        {
            string address = ParseServer(server.Text).AbsoluteUri;
            bool add = !server.Items.Contains(address);
            if (add && server.Items.Count >= BookmarkLimit)
            {
                info.Text = "已收藏 32 个地址，本次未保存。";
                return;
            }
            var rows = new List<string>();
            foreach (string row in server.Items)
            {
                rows.Add(row);
            }
            if (add)
            {
                rows.Add(address);
            }
            WriteBookmarkRows(rows);
            if (add)
            {
                server.Items.Add(address);
            }
            info.Text = "已保存服务器地址";
        }
        catch (FormatException)
        {
            info.Text = "无法收藏：请检查本机或局域网地址格式。";
        }
        catch (IOException)
        {
            info.Text = "收藏未写入，已有列表未更改。";
        }
        catch (UnauthorizedAccessException)
        {
            info.Text = "没有写入收藏文件的权限，已有列表未更改。";
        }
    }

    void WriteBookmarkRows(List<string> rows)
    {
        string folder = Path.GetDirectoryName(bookmarks);
        Directory.CreateDirectory(folder);
        string staged = Path.Combine(folder, Guid.NewGuid().ToString("N") + ".tmp");
        try
        {
            File.WriteAllLines(staged, rows);
            if (File.Exists(bookmarks))
            {
                File.Replace(staged, bookmarks, null);
            }
            else
            {
                File.Move(staged, bookmarks);
            }
        }
        finally
        {
            File.Delete(staged);
        }
    }

    internal static GmBatchPreviewReport PreviewCommandBookmarkBatch(string operatorRole,
        IEnumerable<GmBatchCommandRequest> batch)
    {
        return GmBatchAuditExporter.PreviewBatch(operatorRole, batch);
    }

    internal GmBatchPreviewReport PreviewActiveCommandBatch(IEnumerable<GmBatchCommandRequest> batch)
    {
        string role = active != null ? active.Role : string.Empty;
        GmBatchPreviewReport report = PreviewCommandBookmarkBatch(role, batch);
        info.Text = report.AllPassed
            ? "批量书签预演通过：" + report.AcceptedCount + "/" + report.TotalCount + " 条合法，未发送网络请求。"
            : "批量书签预演拦截：" + report.RejectedCount + "/" + report.TotalCount + " 条异常，已阻断发送。";
        return report;
    }
}
}
