# 本目标只构建独立的非战斗展示库；不链接旧游戏加载器，不使用任何客户端注入。
MM_SOURCE = zenith_motion_match.cpp zenith_motion_transition.cpp
MM_FLAGS = -std=c++17 -O3 -Wall -Wextra -Werror -ffp-contract=off -fno-fast-math -shared -fvisibility=hidden
.PHONY: motion-match
motion-match:
	$(CXX) $(MM_FLAGS) -fPIC $(MM_SOURCE) -o "$(OUT)/libzenith_motion_match.so"

# 明确给出已安装的 MinGW-w64 bin 目录，且只做普通独立 DLL：绝不加载到游戏。
.PHONY: motion-match-windows
motion-match-windows:
	"$(MINGW_BIN)/i686-w64-mingw32-g++-posix" $(MM_FLAGS) -static -Wl,--no-insert-timestamp $(MM_SOURCE) -o "$(OUT)/motion_i686.dll"
	"$(MINGW_BIN)/x86_64-w64-mingw32-g++-posix" $(MM_FLAGS) -static -Wl,--no-insert-timestamp $(MM_SOURCE) -o "$(OUT)/motion_x86_64.dll"
