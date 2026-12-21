// 【模块职责】可中断的顺序缓存预读。
// 【上游入口与下游输出】按 Program 和 LaunchOptions 读取本机配置，通过档位设定及 Windows 接口启动客户端。
// 【线程模型与不变量】区分启动窗口与后台温控/预热线程；保持默认档位和进程退出清理。
// 【安全修改指南（供人类与轻量 AI 阅读）】修改档位、路径或温控前复测启动参数，并在 Windows 隔离目录验证。
using System;
using System.Diagnostics;
using System.Collections.Generic;
using System.Globalization;
using System.Security.Cryptography;
using System.Drawing;
using System.IO;
using System.Net.Sockets;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;
using System.Xml;

namespace KritikaOfflineLauncher
{
internal sealed class FileCacheWarmer : IDisposable
{
    private readonly Queue<Work> jobs = new Queue<Work>();
    private readonly Thread[] threads;
    private readonly Stopwatch clock = Stopwatch.StartNew();
    private volatile bool stopped;
    private long readBytes;
    private int completeFiles;

    private sealed class Work
    {
        public string Path;
        public long Bytes;
    }

    private readonly ThermalMonitor thermal;
    [DllImport("kernel32.dll")]
    private static extern IntPtr GetCurrentThread();
    [DllImport("kernel32.dll")]
    private static extern bool SetThreadPriority(IntPtr thread, int mode);
    private static IEnumerable<string> Indexed(string baseDir, string root)
    {
        string path = Path.Combine(baseDir, "p9_warmup_paths.txt");
        if (!File.Exists(path) || (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0 ||
            new FileInfo(path).Length > 4 * 1024 * 1024)
        {
            yield break;
        }

        string prefix = root.TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
        int count = 0;
        foreach (string line in File.ReadLines(path))
        {
            if (++count > 20000)
            {
                yield break;
            }

            if (!Regex.IsMatch(line, @"^[\w /.-]{1,224}\.(?:dds|mesh|exportedmap|modelinfo)$",
                               RegexOptions.IgnoreCase | RegexOptions.CultureInvariant) ||
                line.Contains("..") || line.StartsWith("/"))
            {
                continue;
            }

            string file = Path.GetFullPath(Path.Combine(root, line));
            if (file.Length > 250 || !file.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
            {
                continue;
            }

            bool safe = true;
            for (string parent = Path.GetDirectoryName(file); !String.IsNullOrEmpty(parent);
                 parent = Path.GetDirectoryName(parent))
            {
                if (!Directory.Exists(parent) ||
                    (File.GetAttributes(parent) & FileAttributes.ReparsePoint) != 0)
                {
                    safe = false;
                    break;
                }
                if (String.Equals(root, parent, StringComparison.OrdinalIgnoreCase))
                {
                    break;
                }
            }
            if (safe)
            {
                yield return file;
            }
        }
    }
    public FileCacheWarmer(string baseDir, bool fast, int budgetMiB, ThermalMonitor sensor)
    {
        string resource = Path.GetFullPath(Path.Combine(baseDir, "..", "Resource"));
        thermal = sensor;
        string root = Path.GetPathRoot(resource);
        if (budgetMiB <= 0 || string.IsNullOrEmpty(root) || root.StartsWith(@"\\", StringComparison.Ordinal) ||
            new DriveInfo(root).DriveType == DriveType.Network)
        {
            threads = new Thread[0];
            return;
        }
        string overlay = Path.Combine(baseDir, fast ? "fast_overlay_p4" : "fast_overlay");
        string database = Path.Combine(resource, "Common", "Database");
        string apple = Path.Combine(resource, "AppleMain");
        string[] keys = { Pick(Path.Combine(overlay, "PerformanceStateReferenceTable.xml"),
                               Path.Combine(apple, "PerformanceStateReferenceTable.xml")),
                          Path.Combine(database, "ActionList.xml"),
                          Path.Combine(database, "ItemList.xml"),
                          Pick(Path.Combine(overlay, "Database", "FontConfig_zh-Hans.txt"),
                               Path.Combine(database, "FontConfig_zh-Hans.txt")),
                          Pick(Path.Combine(apple, "UI2", "main.swf"), Path.Combine(apple, "main.swf"),
                               Path.Combine(baseDir, "main.swf")),
                          Pick(Path.Combine(overlay, "Database", "FontConfig.txt"),
                               Path.Combine(database, "FontConfig.txt")),
                          Path.Combine(database, "DBList.xml") };
        long budget = P9Adapter.Warmup(budgetMiB) * 1024L * 1024L;
        var items = new List<string>(keys);
        try
        {
            items.AddRange(Indexed(baseDir, resource));
        }
        catch (IOException)
        {
            FallbackJournal.Observe(FallbackKind.Warmup);
        }
        catch (UnauthorizedAccessException)
        {
            FallbackJournal.Observe(FallbackKind.Warmup);
        }
        HashSet<string> seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (string path in items)
        {
            if (budget <= 0 || path == null || !seen.Add(path))
            {
                continue;
            }

            try
            {
                FileInfo info = new FileInfo(path);
                if (!info.Exists || (info.Attributes & FileAttributes.ReparsePoint) != 0)
                {
                    continue;
                }

                long bytesToRead = Math.Min(budget, Math.Min(info.Length, 40L * 1024 * 1024));
                if (bytesToRead > 0)
                {
                    jobs.Enqueue(new Work { Path = path, Bytes = bytesToRead });
                    budget -= bytesToRead;
                }
            }
            catch (IOException)
            {
                FallbackJournal.Observe(FallbackKind.Warmup);
            }
            catch (UnauthorizedAccessException)
            {
                FallbackJournal.Observe(FallbackKind.Warmup);
            }
        }
        threads = new Thread[Math.Min(1, jobs.Count)];
        for (int workerIndex = 0; workerIndex < threads.Length; workerIndex++)
        {
            threads[workerIndex] = new Thread(Run);
            threads[workerIndex].IsBackground = true;
            threads[workerIndex].Priority = ThreadPriority.BelowNormal;
            threads[workerIndex].Start();
        }
    }

    private static string Pick(params string[] paths)
    {
        foreach (string path in paths)
        {
            if (File.Exists(path))
            {
                return path;
            }
        }

        return null;
    }

    private void Run()
    {
        bool background = NativeMethods.IsVistaOrLater() && SetThreadPriority(GetCurrentThread(), 0x00010000);
        try
        {
            RunSequential();
        }
        finally
        {
            if (background)
            {
                SetThreadPriority(GetCurrentThread(), 0x00020000);
            }
        }
    }

    private void RunSequential()
    {
        byte[] buffer = new byte[1024 * 1024];
        while (!stopped && thermal.Level < 2 && clock.ElapsedMilliseconds < 9000)
        {
            Work work;
            lock (jobs)
            {
                if (jobs.Count == 0)
                {
                    return;
                }
                work = jobs.Dequeue();
            }
            try
            {
                ReadWarmupFile(work, buffer);
            }
            catch (IOException)
            {
                FallbackJournal.Observe(FallbackKind.FileRead);
            }
            catch (UnauthorizedAccessException)
            {
                FallbackJournal.Observe(FallbackKind.FileRead);
            }
        }
    }

    private void ReadWarmupFile(Work work, byte[] buffer)
    {
        using (FileStream stream = new FileStream(work.Path, FileMode.Open, FileAccess.Read,
                                                  FileShare.ReadWrite | FileShare.Delete, buffer.Length,
                                                  FileOptions.SequentialScan))
        {
            long left = work.Bytes;
            while (left > 0 && !stopped && thermal.Level < 2 && clock.ElapsedMilliseconds < 9000)
            {
                int bytesRead = stream.Read(buffer, 0, (int)Math.Min(buffer.Length, left));
                if (bytesRead == 0)
                {
                    break;
                }

                left -= bytesRead;
                if (thermal.Level == 1)
                {
                    Thread.Sleep(10);
                }

                Interlocked.Add(ref readBytes, bytesRead);
            }
            if (left == 0)
            {
                Interlocked.Increment(ref completeFiles);
            }
        }
    }

    public void Stop(LaunchTrace trace)
    {
        stopped = true;
        trace.Mark("warmup_bytes", Interlocked.Read(ref readBytes));
        trace.Mark("warmup_completed_files", Interlocked.CompareExchange(ref completeFiles, 0, 0));
    }

    public void Dispose()
    {
        stopped = true;
        foreach (Thread thread in threads)
        {
            thread.Join(100);
        }
    }
}
}
