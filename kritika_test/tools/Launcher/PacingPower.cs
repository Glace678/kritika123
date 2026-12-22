// 【模块职责】按已报告的供电和温控状态选择游戏前台调度优先级，不猜温度或未知供电。
// 【上游入口与下游输出】FramePacingGovernor 接收 Windows 供电枚举，再将结果用于自身游戏进程。
// 【线程模型与不变量】状态归启动器消息循环；读数未知沿用上次，前后台切换不写玩家文件。
// 【安全修改指南】对照拔电、插电、未知和过热四种路径；优先级不是游戏实际帧率或功耗证据。
using System.Diagnostics;

namespace KritikaOfflineLauncher
{
internal static class PacingPower
{
    // Windows PowerLineStatus: Offline=0, Online=1; Unknown must not act like a wall plug.
    internal static bool OnBattery(bool previous, int reportedLine)
    {
        switch (reportedLine)
        {
            case 0: return true;
            case 1: return false;
            default: return previous;
        }
    }

    internal static ProcessPriorityClass ForegroundPriority(bool onBattery, int thermalLevel)
    {
        return onBattery || thermalLevel >= 2 ? ProcessPriorityClass.AboveNormal : ProcessPriorityClass.High;
    }
}
}
