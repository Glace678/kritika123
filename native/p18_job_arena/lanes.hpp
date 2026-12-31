// 【职责】一个同步所有者 + 可选的一个长寿命工作线程，以 64–256 个元素为一片。
// 【上下游】宿主只在单一所有者线程调用 run；方法返回后才归还所有输入与结果。
// 【不变量】队列无锁；新轮启动和完成才使用条件变量，不把整个调度器误称完全无锁。
// 【修改指南】回调 noexcept，只处理自己片段；不要在音频回调/原游戏线程内等待此服务。
#pragma once
#include <condition_variable>
#include <mutex>
#include <stdexcept>
#include <thread>

#include "deque.hpp"
namespace p18::jobs {
using Work = void (*)(void*, std::uint32_t) noexcept;
struct Counts {
    std::uint32_t owner{}, stolen{};
};
template <class Queue>
class BasicLanes {
    Queue deque;
    std::mutex gate;
    std::condition_variable change;
    std::thread worker;
    Work fn{};
    void* ctx{};
    std::uint64_t epoch{}, finished{};
    bool quit{};
    std::uint32_t stolen{};
    void background() noexcept {
        std::uint64_t seen = 0;
        for (;;) {
            std::unique_lock g(gate);
            change.wait(g, [&] {
                return quit || epoch != seen;
            });
            if (quit) {
              return;
            }
            seen = epoch;
            g.unlock();
            std::uint32_t done = 0, id = 0;
            for (;;) {
                const auto status = deque.steal_status(id);
                if (status == StealStatus::ok) {
                    fn(ctx, id);
                    ++done;
                } else if (status == StealStatus::abort) {
                    std::this_thread::yield();
                } else {
                    break;
                }
            }
            g.lock();
            stolen = done;
            finished = seen;
            g.unlock();
            change.notify_one();
        }
    }

   public:
    explicit BasicLanes(unsigned count) {
        if (count != 1 && count != 2) {
          throw std::invalid_argument("p18::jobs::Lanes only supports 1 or 2 lanes");
        }
        if (count == 2) {
          worker = std::thread(&BasicLanes::background, this);
        }
    }
    BasicLanes(const BasicLanes&) = delete;
    BasicLanes& operator=(const BasicLanes&) = delete;
    ~BasicLanes() {
        if (!worker.joinable()) {
          return;
        }
        {
            std::lock_guard g(gate);
            quit = true;
        }
        change.notify_one();
        worker.join();
    }
    bool run(std::uint32_t n, Work work, void* context, bool background_only, Counts& counts) {
        if (!work || !n || n > 16384 || (background_only && !worker.joinable())) {
          return false;
        }
        for (std::uint32_t i = 0; i < n; ++i) {
            if (!deque.push(i)) {
                std::uint32_t discard{};
                while (deque.pop(discard)) {
                }
                return false;
            }
        }
        counts = {};
        if (worker.joinable()) {
            {
                std::lock_guard g(gate);
                fn = work;
                ctx = context;
                ++epoch;
            }
            change.notify_one();
        }
        std::uint32_t id;
        while (!background_only && deque.pop(id)) {
            work(context, id);
            ++counts.owner;
        }
        if (worker.joinable()) {
            std::unique_lock g(gate);
            change.wait(g, [&] {
                return finished == epoch;
            });
            counts.stolen = stolen;
        }
        return counts.owner + counts.stolen == n;
    }
    bool lockfree() const noexcept { return deque.lockfree(); }
};
using Lanes = BasicLanes<Deque>;
}  // namespace p18::jobs
