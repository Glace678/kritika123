# 现有正当独立练习 DLR1 播放器 + P18 显示姿态；不链接任何商业游戏进程或加载器。
BOX_SRC=zenith_arena.cpp zenith_ground_v2.cpp zenith_gaze_v2.cpp
BOX_FLAGS=-std=c++20 -O3 -Wall -Wextra -Werror -ffp-contract=off -fno-fast-math -shared
.PHONY: pose-timebox pose-timebox-windows
pose-timebox:
	$(CXX) $(BOX_FLAGS) -fPIC $(BOX_SRC) -o "$(OUT)/libp18_pose_timebox.so"
pose-timebox-windows:
	"$(MINGW_BIN)/i686-w64-mingw32-g++-posix" $(BOX_FLAGS) -msse2 -mfpmath=sse -static -s -Wl,--no-insert-timestamp,--export-all-symbols $(BOX_SRC) -o "$(OUT)/p18_pose_timebox_i686.dll"
	"$(MINGW_BIN)/x86_64-w64-mingw32-g++-posix" $(BOX_FLAGS) -static -s -Wl,--no-insert-timestamp,--export-all-symbols $(BOX_SRC) -o "$(OUT)/p18_pose_timebox_x64.dll"
