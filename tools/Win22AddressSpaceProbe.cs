// 【模块职责】测量本程序真正的 Windows x86 地址空间与工作集，不读写其他进程。
// 【上游入口与下游输出】csc /platform:x86 编译；输出当前进程的空闲连续块、提交和回收证据。
// 【线程模型与不变量】一次只保留 256 MiB、提交并实际触碰 16 MiB；退出时完整释放。
// 【安全修改指南】禁止把小型自有探针当作 JFZR.exe 四小时内存、手机功耗或生产队列证据。
using System;
using System.Diagnostics;
using System.Globalization;
using System.Runtime.InteropServices;

internal static class Win22AddressSpaceProbe
{
    private const uint MemCommit = 0x1000;
    private const uint MemReserve = 0x2000;
    private const uint MemRelease = 0x8000;
    private const uint MemFree = 0x10000;
    private const uint PageReadWrite = 4;
    private const int MiB = 1024 * 1024;

    [StructLayout(LayoutKind.Sequential)]
    private struct Region
    {
        internal IntPtr BaseAddress;
        internal IntPtr AllocationBase;
        internal uint AllocationProtect;
        internal UIntPtr RegionSize;
        internal uint State;
        internal uint Protect;
        internal uint Type;
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern UIntPtr VirtualQuery(IntPtr address, out Region region, UIntPtr size);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern IntPtr VirtualAlloc(IntPtr address, UIntPtr bytes, uint mode, uint prot);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool VirtualFree(IntPtr address, UIntPtr bytes, uint mode);

    private static ulong LargestFree()
    {
        ulong cursor = 0;
        ulong biggest = 0;
        var size = (UIntPtr)Marshal.SizeOf(typeof(Region));
        while (cursor < (1UL << 32))
        {
            Region found;
            var addr = new IntPtr(unchecked((int)(uint)cursor));
            if (VirtualQuery(addr, out found, size) == UIntPtr.Zero)
            {
                break;
            }
            ulong length = found.RegionSize.ToUInt64();
            ulong next = unchecked((uint)found.BaseAddress.ToInt32()) + length;
            if (length == 0 || next <= cursor)
            {
                throw new InvalidOperationException("Invalid memory region progression");
            }
            if (found.State == MemFree)
            {
                biggest = Math.Max(biggest, length);
            }
            cursor = next;
        }
        return biggest;
    }

    private static long WorkingSet()
    {
        using (Process own = Process.GetCurrentProcess())
        {
            own.Refresh();
            return own.WorkingSet64;
        }
    }

    private static IntPtr Reserve(int bytes)
    {
        var block = VirtualAlloc(IntPtr.Zero, (UIntPtr)bytes, MemReserve, PageReadWrite);
        if (block == IntPtr.Zero)
        {
            throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
        }
        return block;
    }

    private static int Touch(IntPtr address, int bytes)
    {
        if (VirtualAlloc(address, (UIntPtr)bytes, MemCommit, PageReadWrite) != address)
        {
            throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
        }
        int pages = 0;
        for (int offset = 0; offset < bytes; offset += Environment.SystemPageSize)
        {
            Marshal.WriteByte(address, offset, 73);
            if (Marshal.ReadByte(address, offset) != 73)
            {
                throw new InvalidOperationException("Committed page did not read back");
            }
            pages++;
        }
        return pages;
    }

    private static void Emit(string key, ulong value)
    {
        Console.WriteLine(key + "=" + value.ToString(CultureInfo.InvariantCulture));
    }

    public static int Main()
    {
        if (Environment.OSVersion.Platform != PlatformID.Win32NT || IntPtr.Size != 4)
        {
            Console.Error.WriteLine("Requires a real Windows 32-bit process");
            return 2;
        }
        Emit("pointer_bytes", (ulong)IntPtr.Size);
        Emit("os_is_64_bit", Environment.Is64BitOperatingSystem ? 1UL : 0UL);
        Emit("largest_free_before", LargestFree());
        Emit("working_set_before", (ulong)WorkingSet());
        const int reserved = 256 * MiB;
        const int committed = 16 * MiB;
        IntPtr block = Reserve(reserved);
        try
        {
            Emit("reserved_bytes", reserved);
            Emit("committed_bytes", committed);
            Emit("pages_read_back", (ulong)Touch(block, committed));
            Emit("largest_free_during", LargestFree());
            Emit("working_set_during", (ulong)WorkingSet());
        }
        finally
        {
            if (!VirtualFree(block, UIntPtr.Zero, MemRelease))
            {
                throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
            }
        }
        Emit("largest_free_after_release", LargestFree());
        Emit("working_set_after_release", (ulong)WorkingSet());
        return 0;
    }
}
