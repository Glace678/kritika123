# Linux 副本诊断与受控演练

`kritika-linux-play.sh` 是 Linux 兼容性入口，不包含游戏、驱动、Wine、Proton、DXVK 或其他二进制。
本目录的 [手柄演练](PRACTICE.md) 使用离线练习进程，**不**向运行中的游戏合成按键。

## 先只查，不启动

要求非 root 桌面会话、Python 3.10+、本地显示、Pactl 可读的同用户 PulseAudio 或 PipeWire-Pulse 套接字。
Wine、vulkaninfo、glxinfo、pactl 只在系统标准目录查找。混合 GPU 下不会拼接两个设备的能力。

```sh
cd cross_platform_runtimes/linux
sh kritika-linux-play.sh doctor
```

doctor 正常退出只说明生成了能力报告。无图形会话、软件绘制、只有 Vulkan 加载器、音频未确认时，
不能据此判断机器能启动。本地计划使用硬件 Vulkan 1.3 设备及 DXVK，或有硬件 OpenGL 3.3 的
WineD3D；探测不到时拒绝继续。64 位驱动可用**不代表** PE32 的运行库/驱动可用。

## 明确选择目标

仅用自己信任、完整、专用、可丢弃、名为 `kritika_test` 的本地副本和**独立记录的**可执行文件摘要。
不接受另一台机器的私有配置。三份 XML/INI 仍按当前仓库版本独立核对 SHA-256，只允许唯一的 ASCII
大小写变体；同名折叠冲突、链接、共享可写文件或摘要不符仍被拒绝。EXE 与 DLL 文件名必须完全匹配。
状态目录须尚不存在；其父目录须归本人且权限为 0700，与游戏树不相交。传入绝对物理路径。

```sh
sh kritika-linux-play.sh plan \
    --isolated-copy "$GAME_COPY" --game-sha256 "$KNOWN_EXE_SHA256" \
    --new-state "$PRIVATE_DIR/session01" --renderer wined3d
```

- 默认走标准 Wine。若要用自己已安装在副本中的 32 位 DXVK，另传 `--dxvk-sha256` 与可信摘要，
  将 renderer 设为 dxvk。没有该摘要时拒绝存在本地 d3d9.dll 的副本。
- 改用 Steam 管理的 Proton：加 `--steam "$STEAM_ROOT" --proton "$PROTON_EXECUTABLE"`，
  使用内置 DXVK 或显式要求 wined3d；不同时使用游戏目录中的 DXVK。
- `plan` 不启动游戏。只有本机明确希望运行该测试副本时才将 `plan` 改作 `play`。同一新状态目录只用一次。
  入口不选择账号、注册服务、下载组件或修改用户全局设置。游戏本身和兼容运行时是独立进程；
  新前缀不是安全沙箱，不应运行来源不明的软件，也不要用正式服务器、原库存档或原件测试。

启动参数沿用本地 `KritikaLauncher.cs` 的 `--config`，传递已验证配置文件的实际文件名。
这一规则不是游戏资产 VFS，也不表明 Wine 已读取游戏内其他资源。子进程仅请求 48 kHz、
256 帧节拍与 Pulse 10 ms 延时；设备采样率是探测值，端到端延时必须另测。同步策略保留运行时默认。
显示器、音频、Vulkan 和 Steam 环境仅供本机诊断，不在报告中保存声卡名、GPU 序列号或文件系统路径。

## 三项分开验收

1. `python3 -IB test_linux_play.py` 验证输入、参数、PE 格式和能力选择逻辑。没有物理显示器时不要把
   doctor 的成功退出当作启动成功。
2. `python3 -IB test_verify_volume.py` 在合成元数据上检验大小写折叠、路径和歧义拒绝；
   `verify_volume.py --help` 列出独立库存清单与索引摘要参数。元数据定位成功不证明载荷可读。
   再用 `python3 -m kritika_client_toolkit fold --help` 查看已装入热包的逐字节只读测试。
3. 真机只在副本中验证进城、转场、焦点切换、声音与输入，分别保存设备档、实际渲染后端、32 位驱动、
   采样率、帧时间和可回滚性。未实跑的设备必须标未验证，不能用练习进程或云端软件绘制替代。

设计参考：[Proton](https://github.com/ValveSoftware/Proton/blob/proton_10.0/README.md)、
[Wine](https://manpages.debian.org/trixie/wine/wine.1.en.html)、
[PipeWire](https://docs.pipewire.org/page_man_pipewire_1.html)。
