// 【职责】仅把已获焦且属于本进程的可见应用窗口的左右鼠标动作交给本机 SPSC。
// 【上下游】正常窗口先调用 bind，再在自己的 WM_INPUT 消息中传句柄；不创建隐藏窗口。
// 【不变量】不注册后台/键盘采集，不保存文本、原坐标、扫描码、窗口标题或设备身份。
// 【修改指南】原生消息只可绑定独立自有程序；不能据交叉构建宣称物理鼠标达到 1000Hz。
#include "l170_focus_guard.h"
#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>

#include <atomic>
void* p18_queue_get_witness(void* p);
namespace {
bool ours(HWND w) {
    if (!w || !IsWindowVisible(w) || GetForegroundWindow() != w) {
      return false;
    }
    DWORD pid = 0;
    GetWindowThreadProcessId(w, &pid);
    return pid == GetCurrentProcessId();
}
}  // namespace
extern "C" int p18_bind_owned_foreground_mouse(void* q, void* window) {
    auto w = static_cast<HWND>(window);
    if (!q || !ours(w)) {
      return 0;
    }
    RAWINPUTDEVICE d{1, 2, 0, w};
    if (RegisterRawInputDevices(&d, 1, sizeof(d)) == FALSE) {
      return 0;
    }
    p18_internal::set_foreground_owned(q, 1u);
    return 1;
}
extern "C" int p18_route_owned_mouse(void* q, void* window, void* handle, uint64_t t) {
    if (!q) {
      return 0;
    }
    auto w = static_cast<HWND>(window);
    if (!ours(w)) {
      p18_internal::recover_focus_loss_if_needed(q, window, t);
      return 0;
    }
    p18_internal::set_foreground_owned(q, 1u);
    if (!handle || !t) {
      return 0;
    }
    RAWINPUT raw{};
    UINT n = sizeof(raw);
    if (GetRawInputData(static_cast<HRAWINPUT>(handle), RID_INPUT, &raw, &n, sizeof(RAWINPUTHEADER)) !=
        sizeof(RAWINPUT)) {
      return 0;
    }
    if (raw.header.dwType != RIM_TYPEMOUSE || GET_RAWINPUT_CODE_WPARAM(raw.header.wParam) != RIM_INPUT) {
      return 0;
    }
    if ((raw.data.mouse.usFlags & MOUSE_MOVE_ABSOLUTE) == 0) {
      const int32_t dx = static_cast<int32_t>(raw.data.mouse.lLastX);
      const int32_t dy = static_cast<int32_t>(raw.data.mouse.lLastY);
      if (dx != 0 || dy != 0) {
        if (void* witness = p18_queue_get_witness(q)) {
          p18_witness_record_mouse_delta(witness, dx, dy, t);
        }
      }
    }
    const USHORT flags = raw.data.mouse.usButtonFlags;
    constexpr USHORT bits[] = {RI_MOUSE_LEFT_BUTTON_DOWN, RI_MOUSE_LEFT_BUTTON_UP,
                               RI_MOUSE_RIGHT_BUTTON_DOWN, RI_MOUSE_RIGHT_BUTTON_UP};
    static std::atomic<uint32_t> seq{};
    int accepted = 0;
    for (unsigned i = 0; i < 4; i++) {
      if (flags & bits[i]) {
          accepted += p18_pulse_push(q, {t, ++seq, i + 1});
        }
    }
    return accepted;
}
#else
extern "C" int p18_bind_owned_foreground_mouse(void*, void*) { return 0; }
extern "C" int p18_route_owned_mouse(void* q, void* window, void*, uint64_t t) {
    if (q) {
      p18_internal::recover_focus_loss_if_needed(q, window, t);
    }
    return 0;
}
#endif
