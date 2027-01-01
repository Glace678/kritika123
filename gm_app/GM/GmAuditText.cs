// 【模块职责】保留预览、干跑报告、历史快照各自的 JSON 文本格式并计算标准 UTF-8 摘要。
// 【上游入口与下游输出】三个离线导出器传入报告字符串，写入既有 JSON 输出；不重新查询或执行指令。
// 【线程模型与不变量】无共享可变状态。三个格式对换行、退格和 DEL 有不同的历史字节约定。
// 【安全修改指南（供人类与轻量 AI 阅读）】修改转义时逐字节对照三种旧格式，不要把摘要等价当成文本等价。
using System.Globalization;
using System.Security.Cryptography;
using System.Text;

namespace Kritika
{
internal static class GmAuditText
{
    internal enum Style { Preview, DryRun, Snapshot }

    internal static string EscapePreview(string text)
    {
        return Escape(text, Style.Preview);
    }

    internal static string EscapeDryRun(string text)
    {
        return Escape(text, Style.DryRun);
    }

    private static string Escape(string text, Style style)
    {
        if (string.IsNullOrEmpty(text))
        {
            return string.Empty;
        }
        var output = new StringBuilder(text.Length);
        AppendEscaped(output, text, style);
        return output.ToString();
    }

    internal static void AppendEscaped(StringBuilder output, string text, Style style)
    {
        foreach (char value in text)
        {
            string simple = ShortEscape(value, style);
            if (simple != null)
            {
                output.Append(simple);
                continue;
            }
            if (value < ' ' || (style == Style.Preview && value == 0x7f))
            {
                output.Append("\\u").Append(((int)value).ToString("x4", CultureInfo.InvariantCulture));
                continue;
            }
            output.Append(value);
        }
    }

    private static string ShortEscape(char value, Style style)
    {
        switch (value)
        {
            case '"':
                return "\\\"";
            case '\\':
                return "\\\\";
            case '\r':
                return style == Style.Preview ? null : "\\r";
            case '\n':
                return style == Style.Preview ? null : "\\n";
            case '\t':
                return style == Style.Preview ? null : "\\t";
            case '\b':
                return style == Style.Snapshot ? "\\b" : null;
            case '\f':
                return style == Style.Snapshot ? "\\f" : null;
            default:
                return null;
        }
    }

    internal static string Digest(string canonicalJson)
    {
        using (var sha = SHA256.Create())
        {
            byte[] bytes = sha.ComputeHash(Encoding.UTF8.GetBytes(canonicalJson));
            var hex = new StringBuilder(bytes.Length * 2);
            foreach (byte value in bytes)
            {
                hex.Append(value.ToString("x2", CultureInfo.InvariantCulture));
            }
            return hex.ToString();
        }
    }
}
}
