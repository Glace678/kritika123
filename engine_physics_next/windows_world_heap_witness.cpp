// 【职责】从普通 Win64 C++ 进程跨公开 ABI 同时验证未插桩和计数版滨水 DLL。
// 【上下游】两个绝对 DLL 路径；同一输入下比较物理公共状态和实际分配次数。
// 【不变量】只加载调用者给出的本项目新产物，不接触游戏进程或系统钩子。
// 【复核】与单独 Python ctypes 宿主对照；两种宿主的通过/失败分别记录。
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include "zenith_world_v2.h"
#include <cmath>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <stdexcept>

namespace {
class Library {
public:
  explicit Library(const wchar_t *path) {
    if (!std::filesystem::path(path).is_absolute()) {
      throw std::invalid_argument("absolute DLL paths required");
    }
    module = LoadLibraryExW(path, nullptr, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!module) {
      throw std::runtime_error("cannot load project DLL");
    }
  }
  Library(const Library &) = delete;
  Library &operator=(const Library &) = delete;
  ~Library() { FreeLibrary(module); }
  template <class F> F symbol(const char *name) const {
    auto entry = GetProcAddress(module, name);
    if (entry == nullptr) {
      throw std::runtime_error(name);
    }
    return reinterpret_cast<F>(entry);
  }

private:
  HMODULE module{};
};

class World {
public:
  explicit World(const Library &dll)
      : destroy(dll.symbol<decltype(&kw2_destroy)>("kw2_destroy")),
        input(dll.symbol<decltype(&kw2_control)>("kw2_control")),
        advance(dll.symbol<decltype(&kw2_step)>("kw2_step")),
        read(dll.symbol<decltype(&kw2_view)>("kw2_view")),
        handle(dll.symbol<decltype(&kw2_create)>("kw2_create")(1)) {
    if (!handle) {
      throw std::runtime_error("cannot create owned world");
    }
  }
  World(const World &) = delete;
  World &operator=(const World &) = delete;
  ~World() { destroy(handle); }
  bool start() const { return input(handle, .9, 0, 1, 1) != 0; }
  bool step() const { return advance(handle, 1. / 60.) != 0; }
  const Kw2View *view() const { return read(handle); }

private:
  decltype(&kw2_destroy) destroy;
  decltype(&kw2_control) input;
  decltype(&kw2_step) advance;
  decltype(&kw2_view) read;
  void *handle{};
};

int compare(const Library &production, const Library &measured) {
  const auto begin = measured.symbol<void (*)()>("p22_count_begin");
  const auto end = measured.symbol<unsigned long long (*)()>("p22_count_end");
  const auto viewSize = production.symbol<decltype(&kw2_view_bytes)>("kw2_view_bytes")();
  if (viewSize != sizeof(Kw2View) || measured.symbol<decltype(&kw2_view_bytes)>("kw2_view_bytes")() != viewSize) {
    throw std::runtime_error("public view size differs");
  }
  World left(production);
  begin();
  World right(measured);
  const auto positive = end();
  if (positive != 1 || !left.start() || !right.start()) {
    throw std::runtime_error("positive control or input rejected");
  }
  const auto initial = left.view()->water_mass;
  for (int frame = 0; frame < 72; ++frame) {
    const bool a = left.step();
    begin();
    const bool b = right.step();
    const auto count = end();
    if (!a || !b || count != 0 || std::memcmp(left.view(), right.view(), viewSize) != 0) {
      throw std::runtime_error("frame, allocation or public state differs");
    }
  }
  const auto *v = left.view();
  if (v->fault || v->tick != 72 || v->microsteps != 288 || std::abs(v->water_mass - initial) >= 1e-8) {
    throw std::runtime_error("tick or mass invariant failed");
  }
  std::printf("{\"frames\":72,\"substeps\":288,\"active_cpp_allocations\":0,\"positive_control\":1,"
              "\"equal_views\":72,\"mass_start\":%.17g,\"mass_end\":%.17g}\n", initial, v->water_mass);
  return 0;
}
}

int wmain(int argc, wchar_t **argv) {
  if (argc != 3) {
    std::fputs("Expected production and measured world DLLs\n", stderr);
    return 2;
  }
  try {
    Library production(argv[1]), measured(argv[2]);
    return compare(production, measured);
  } catch (const std::exception &error) {
    std::fprintf(stderr, "%s\n", error.what());
    return 1;
  }
}
