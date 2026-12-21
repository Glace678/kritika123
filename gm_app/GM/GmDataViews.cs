// 【模块职责】选择视图、拉取数据和渲染表格。
// 【上游入口与下游输出】窗口事件驱动 Connection 向授权服务 api/ 发请求，结果回传界面。
// 【线程模型与不变量】UI 更新与后台请求分离，旧连接流不能当作当前响应；不写真实存档。
// 【安全修改指南（供人类与轻量 AI 阅读）】改传输约定须用 IsolatedTransport 夹具复核，不连接真实账户。
using System;
using System.Collections;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Net;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Json = System.Collections.Generic.Dictionary<string, object>;

namespace Kritika
{
internal sealed partial class GMApp
{
    void SelectTab(int tabIndex)
    {
        selected = tabIndex;
        title.Text = Titles[tabIndex];
        search.Visible = tabIndex == 2;
        live.Visible = tabIndex == 0;
        backupBtn.Visible = active != null && active.CanWrite && active.Role == "SUPER_ADMIN" && tabIndex == 6;
        for (int buttonIndex = 0; buttonIndex < tabs.Length; buttonIndex++)
        {
            tabs[buttonIndex].ForeColor = buttonIndex == tabIndex ? Mint : Color.WhiteSmoke;
        }

        ReadView(null);
    }
    void ReadView(string detailKey)
    {
        int id = generation, revisionAtRequest = ++revision;
        var connection = active;
        if (connection == null)
        {
            return;
        }

        string view;
        if (detailKey == null)
        {
            view = Keys[selected];
        }
        else
        {
            view = (selected == 6 ? "inspect&manifest=" : "inventory&id=") + Url(detailKey);
        };
        if (selected == 2 && detailKey == null)
        {
            view += "&q=" + Url(search.Text);
        }

        grid.Columns.Clear();
        info.Text = "读取中…";
        ThreadPool.QueueUserWorkItem(delegate {
            try
            {
                var result = connection.Call("view?view=" + view, null);
                Post(id, delegate {
                    if (revisionAtRequest == revision)
                    {
                        Render((IEnumerable)result["rows"]);
                    }
                });
            }
            catch (Exception error)
            {
                string msg = Error(error);
                Post(id, delegate
                {
                    info.Text = msg;
                });
            }
        });
    }
    void Render(IEnumerable rows)
    {
        grid.Columns.Clear();
        foreach (Json row in rows)
        {
            foreach (string columnName in row.Keys)
            {
                if (!grid.Columns.Contains(columnName))
                {
                    grid.Columns.Add(columnName, columnName);
                }
            }

            int rowIndex = grid.Rows.Add();
            foreach (var entry in row)
            {
                grid.Rows[rowIndex].Cells[entry.Key].Value = entry.Value;
            }
        }
        string modeTxt;
        if (active.Practice)
        {
            modeTxt = "临时演练";
        }
        else
        {
            if (active.CanWrite)
            {
                modeTxt = "GM 读写";
            }
            else
            {
                modeTxt = "只读";
            }
        };
        string selectionHint;
        if (selected == 1 || selected == 2)
        {
            selectionHint = " · 双击角色查看背包";
        }
        else
        {
            if (selected == 6 && active.Role == "SUPER_ADMIN" && grid.Columns.Contains("manifest"))
            {
                selectionHint = " · 双击清单逐块复核";
            }
            else
            {
                selectionHint = "";
            }
        }
        info.Text = active.Role + " · " + modeTxt + " · " + grid.Rows.Count + " 条记录 · " +
                    DateTime.Now.ToLongTimeString() + (selectionHint);
    }
}
}
