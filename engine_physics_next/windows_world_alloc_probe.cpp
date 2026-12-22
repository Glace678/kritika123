// 【职责】在单独的 Windows 测量 DLL 中记录自有物理对象的 C++ 堆分配。
// 【上下游】与未改动的生产 world.o 一起链接；测试宿主仅调用本文件公开的计数器。
// 【不变量】不附加外部进程。未计入系统内部或其他 DLL 分配，不能冒充整机堆跟踪。
// 【验收】真实创建一个世界须恰计一次；每帧对照不插桩生产 DLL 的完整公开视图。
#include <cstdlib>
#include <new>

namespace {
thread_local bool armed = false;
thread_local unsigned long long calls = 0;

void *allocate(std::size_t bytes) {
  void *p = std::malloc(bytes == 0 ? 1 : bytes);
  if (!p) {
    throw std::bad_alloc();
  }
  if (armed) {
    ++calls;
  }
  return p;
}
} // namespace
void *operator new(std::size_t n) { return allocate(n); }
void *operator new[](std::size_t n) { return allocate(n); }
void operator delete(void *p) noexcept { std::free(p); }
void operator delete[](void *p) noexcept { std::free(p); }
void operator delete(void *p, std::size_t) noexcept { std::free(p); }
void operator delete[](void *p, std::size_t) noexcept { std::free(p); }

extern "C" __declspec(dllexport) void p22_count_begin() noexcept {
  calls = 0;
  armed = true;
}
extern "C" __declspec(dllexport) unsigned long long p22_count_end() noexcept {
  armed = false;
  return calls;
}
