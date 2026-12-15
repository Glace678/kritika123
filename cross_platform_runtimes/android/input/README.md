# 触控视图与练习室输入

【模块职责】一个自有 View 处理多指相机、摇杆、五键派生、落点预览及按下/释放。
【上游入口与下游输出】宿主在自己的 ViewGroup 上挂载控件，消费连续轴、视角和显式动作命令。
【线程模型与不变量】所有事件、位置更新和接受回执在同一 UI 线程。给别的线程只传值副本，不传 MotionEvent。
【安全修改指南（供人类与轻量 AI 阅读）】真机、系统输入、Java 重演和职业动作图分开核验，禁止把请求次数记作授权动作。

## 运行入口

把 `src/main/java` 与 `src/android/java` 放入自有 Android 应用源集；测试源不打进应用。使用 Java 8 语言级别与 API 28 编译。
当前未提供真机触摸、马达、GPU、厂商异形屏或最低 API 23 的运行证据，不能仅据平台编译宣称兼容。

```java
TouchRoutes routes = new TouchRoutes(approvedPaths, chainWindowMillis);
TouchProjection.Height heights = TouchProjection.triangularGrid(columns, rows, dx, dz, grid);
TouchProjection ground = new TouchProjection(heights, playerX, playerZ, reach);
ZenithTouchView view = ZenithTouchView.attach(parent, routes, ground);
TouchController input = view.controller();
DuelPad pad = new DuelPad(input);
```

1. `approvedPaths` 必须由宿主从本职业已授权动作中取出，恰好五个槽位，每个 1 至 3 个互异正编号；窗口为 1 至 5000 毫秒。演示中的编号不是原版职业动作定义。
2. `TouchProjection.grid` 是旧的等距双线性接口。`triangularGrid` 支持独立 X/Z 步长，与自有 C++ 视口的对角剖分一致。二者在非共面四点上本来就不同。超出范围不返回虚构的零高。可采样不代表可行走或可施放。
3. 每次改变位置、范围或镜头后，在同一线程调用 `ground.setPose(x,z,range)`、`input.camera(yaw,pitch)`。水平坐标采用 +X 右、+Z 前，+Y 向上；角度为弧度。
4. `ZenithTouchView.onTouchEvent` 顺序处理历史 MOVE 和当前事件，按 pointerId 保存角色归属，不按数组下标。抬起或取消后才释放。焦点丢失、窗口隐藏、View 拆除或尺寸变化都清除持续状态。宿主暂停时调用 `view.pause()`。
5. `view.edit` 只接受安全区内、与其他热区不重叠的新按钮。改变布局会取消当前手势。设备反馈遵从系统设置，可用 `view.setFeedback(false)` 禁用。
6. 正式动作由宿主从 `poll(command)` 取出，不能同时再交给 `DuelPad` 消费。宿主明确接受后才在同一时间基准上调用 `accept(slot,serial,timeMillis)`。旧序号、错误槽、超时或取消后的回执不推进阶段。观察 `dropped()`、`invalidPackets()`、`offGround()`，不得吞掉错误。
7. 在自有双人练习室中，改为每 60 Hz 调用 `pad.sample(rttMillis, interpolationMillis)`，再用 `pad.current(out)` 查出这一步的请求。每次最多消费一个，多个请求排队。接口只传练习室的方向和按钮位，真实位置与动作合法性另验。权威状态的接受事件而非本地点击触发下一段。详见 [练习室](../../../zenith/physics/ARENA.md) 和 [镜头与标签](../../../native_runtime_bridge/camera_director/CAMERA.md)。

## 独立重演

从客户端根目录运行，目录变量由宿主指定。需要 JDK 21、校验过的 API 28 平台文件、自建最新物理库（含镜头接口）、服务源码和授权地图档案。

```sh
python3 -B tools/zenith_physics_tests/touch_verify.py \
  --library "$LIB" --selection "$SELECTION" --server "$SERVER" \
  --android "$SDK28/android.jar" --output "$FRESH_DIR"
```

三份冷 JVM 各跑五万条五指流并保留全部 MOVE 耗时。再将训练地形的每个三角形内部采样与 C++ 视口独立射线对账。最后由双方触摸重演得到练习输入词，与各支持的 C++ 后端逐帧比对。命令只处理自有宿主与本地文件；不部署 APK、不连接服务、不写账户或存档。
