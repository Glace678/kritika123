// 【模块职责】核对本机攻略来源，并以真实 Java 控制台执行普通攻略命令。
// 【上下游】Windows 表单提供当前机主的文件选择；子进程通过 UTF-8 回传 JSON。
// 【线程模型与不变量】一次只拥有一个 Java 子进程；不打开网络、不读其他角色的存档。
// 【修改指南】保留 Unicode 路径、正常错误回显和对本窗口子进程的精确回收。
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace Kritika
{
internal sealed class GuidePaths
{
    internal string ServerJar = "", Libraries = "", Catalog = "", Expected = "", Resource = "";
    internal string Shelf =
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Kritika",
                     "build-guides", "owner.sqlite");

    internal static GuidePaths Load(string path)
    {
        var json = new JavaScriptSerializer();
        var raw =
            json.Deserialize<Dictionary<string, string>>(File.ReadAllText(Local(path), Encoding.UTF8));
        return new GuidePaths { ServerJar = raw["serverJar"],   Libraries = raw["libraryDirectory"],
                                Catalog = raw["catalog"],       Expected = raw["catalogSha256"],
                                Resource = raw["resourceRoot"], Shelf = raw["privateShelf"] };
    }

    internal static string Local(string path)
    {
        if (String.IsNullOrWhiteSpace(path) || !Path.IsPathRooted(path))
        {
            throw new ArgumentException("请选择本机绝对路径。");
        }
        string value = Path.GetFullPath(path);
        if (value.StartsWith(@"\\", StringComparison.Ordinal))
        {
            throw new ArgumentException("本机攻略不读取网络共享。");
        }
        return value;
    }

    internal void Validate()
    {
        ServerJar = Local(ServerJar);
        Libraries = Local(Libraries);
        Catalog = Local(Catalog);
        Resource = Local(Resource);
        Shelf = Local(Shelf);
        if (!File.Exists(ServerJar) || !File.Exists(Catalog) || !Directory.Exists(Libraries) ||
            !Directory.Exists(Resource))
        {
            throw new IOException("找不到选定的服务端 JAR、依赖、攻略库或公式目录。");
        }
        if (ServerJar.Contains(";") || Libraries.Contains(";"))
        {
            throw new ArgumentException("Java 类路径不能包含分号。");
        }
        if (!System.Text.RegularExpressions.Regex.IsMatch(Expected ?? "", "^[0-9a-f]{64}$"))
        {
            throw new ArgumentException("请填 build-book 回执中的 64 位小写 index_sha256。");
        }
    }
}

internal sealed class GuideProcess : IDisposable
{
    readonly object gate = new object();
    Process active;
    bool closed;

    static string Quoted(string value)
    {
        // Windows argv：引号之前反斜线翻倍，结尾反斜线不能吞掉结束引号。
        var output = new StringBuilder("\"");
        int slashes = 0;
        foreach (char ch in value)
        {
            if (ch == '\\')
            {
                slashes++;
                continue;
            }
            if (ch == '"')
            {
                output.Append('\\', 2 * slashes + 1);
                output.Append('"');
            }
            else
            {
                output.Append('\\', slashes);
                output.Append(ch);
            }
            slashes = 0;
        }
        return output.Append('\\', slashes * 2).Append('"').ToString();
    }

    static ProcessStartInfo StartInfo(GuidePaths paths, string role)
    {
        string home = Environment.GetEnvironmentVariable("JAVA_HOME");
        string java = String.IsNullOrEmpty(home) ? "" : Path.Combine(home, "bin", "java.exe");
        if (!File.Exists(java))
        {
            java = "java.exe";
        }
        var args = new List<string> { "-Xms16m", "-Xmx256m", "-cp",
                                      paths.ServerJar + ";" + Path.Combine(paths.Libraries, "*"),
                                      "org.jfzr.feature.zenith.guides.BuildGuideConsole" };
        args.Add(role == null ? "--desktop-roles" : "--desktop-command");
        var info = new ProcessStartInfo(java, String.Join(" ", args.ConvertAll(Quoted).ToArray())) {
            UseShellExecute = false,      CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true,
            RedirectStandardError = true, StandardOutputEncoding = Encoding.UTF8
        };
        info.EnvironmentVariables["KRITIKA_GUIDE_BOOK"] = paths.Catalog;
        info.EnvironmentVariables["KRITIKA_GUIDE_DIGEST"] = paths.Expected;
        info.EnvironmentVariables["KRITIKA_GUIDE_RESOURCE"] = paths.Resource;
        info.EnvironmentVariables["KRITIKA_GUIDE_SHELF"] = paths.Shelf;
        if (role != null)
        {
            info.EnvironmentVariables["KRITIKA_GUIDE_ROLE"] = role;
        }
        return info;
    }

    internal object Execute(GuidePaths paths, string role, string command)
    {
        paths.Validate();
        if (role != null)
        {
            Directory.CreateDirectory(Path.GetDirectoryName(paths.Shelf));
        }
        var info = StartInfo(paths, role);
        using (var child = new Process { StartInfo = info })
        {
            lock (gate)
            {
                if (closed)
                {
                    throw new ObjectDisposedException("窗口已关闭");
                }
                child.Start();
                active = child;
            }
            try
            {
                return Receive(child, command);
            }
            finally
            {
                lock (gate)
                {
                    active = null;
                }
            }
        }
    }

    static object Receive(Process child, string command)
    {
        Task<string> stdout = child.StandardOutput.ReadToEndAsync();
        Task<string> stderr = child.StandardError.ReadToEndAsync();
        if (command != null)
        {
            byte[] input = Encoding.UTF8.GetBytes(command + "\n");
            child.StandardInput.BaseStream.Write(input, 0, input.Length);
        }
        child.StandardInput.Close();
        if (!child.WaitForExit(45000))
        {
            StopOwned(child);
            throw new TimeoutException("本机服务端未在 45 秒内应答。");
        }
        Task.WaitAll(stdout, stderr);
        if (child.ExitCode != 0)
        {
            string[] errors = stderr.Result.Trim().Split('\n');
            string message = errors.Length > 0 ? errors[0].Trim() : "";
            throw new IOException("本机 Java 退出码 " + child.ExitCode + "：" + message);
        }
        var result =
            new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(stdout.Result.Trim());
        if (!(bool)result["ok"])
        {
            throw new InvalidOperationException(Convert.ToString(result["error"]));
        }
        return result["result"];
    }

    static void StopOwned(Process child)
    {
        if (child == null || child.HasExited)
        {
            return;
        }
        try
        {
            child.Kill();
        }
        catch (InvalidOperationException)
        {
            if (!child.HasExited)
            {
                throw;
            }
        }
    }

    public void Dispose()
    {
        lock (gate)
        {
            closed = true;
            StopOwned(active);
        }
    }
}
}
