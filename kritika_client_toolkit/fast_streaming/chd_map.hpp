// 【模块职责】管理 Windows 和类 Unix 的只读整表映射及句柄生命周期。
// 【上游入口与下游输出】接收私有已校验索引路径；映射最多 160 MiB 并向查找器暴露定长视图。
// 【线程模型与不变量】独占管理者不可复制；失败分支也收回文件句柄，映射不写回。
// 【安全修改指南（供人类与轻量 AI 阅读）】调整上限和平台支持时复跑截断、哈希与 MinGW i686 合约。
#pragma once

#include <cstddef>
#include <cstdint>
#include <stdexcept>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#else
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#endif

namespace zenith::stream {
class Mapping {
public:
    explicit Mapping(const char* path) {
        map_readonly(path);
        if (view_ == nullptr) {
            throw std::runtime_error("unable to map a bounded index");
        }
    }

    Mapping(const Mapping&) = delete;
    Mapping& operator=(const Mapping&) = delete;

    ~Mapping() {
#ifdef _WIN32
        UnmapViewOfFile(view_);
#else
        munmap(view_, size_);
#endif
    }

    const std::uint8_t* bytes() const {
        return static_cast<const std::uint8_t*>(view_);
    }

    std::size_t size() const {
        return size_;
    }

private:
    void* view_ = nullptr;
    std::size_t size_ = 0;

    bool valid(std::int64_t length) {
        if (length < 64 || length > (160LL << 20)) {
            return false;
        }
        size_ = std::size_t(length);
        return true;
    }

#ifdef _WIN32
    void map_readonly(const char* path) {
        HANDLE file = CreateFileA(path, GENERIC_READ, FILE_SHARE_READ, nullptr,
                                  OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (file == INVALID_HANDLE_VALUE) {
            return;
        }
        LARGE_INTEGER length{};
        HANDLE map = nullptr;
        if (GetFileSizeEx(file, &length) && valid(length.QuadPart)) {
            map = CreateFileMappingW(file, nullptr, PAGE_READONLY, 0, 0, nullptr);
        }
        CloseHandle(file);
        if (map != nullptr) {
            view_ = MapViewOfFile(map, FILE_MAP_READ, 0, 0, size_);
            CloseHandle(map);
        }
    }
#else
    void map_readonly(const char* path) {
        int file = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
        if (file < 0) {
            return;
        }
        struct stat status{};
        if (fstat(file, &status) == 0 && S_ISREG(status.st_mode) && valid(status.st_size)) {
            void* address = mmap(nullptr, size_, PROT_READ, MAP_PRIVATE, file, 0);
            if (address != MAP_FAILED) {
                view_ = address;
            }
        }
        close(file);
    }
#endif
};
}  // namespace zenith::stream
