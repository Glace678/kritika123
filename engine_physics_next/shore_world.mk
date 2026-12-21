# 自有展景，不链接商业游戏或其加载器。相同源码，3 个平台，固定步长和非融合运算。
SHORE_FLAGS=-std=c++20 -O2 -Wall -Wextra -ffp-contract=off -fno-fast-math -shared
.PHONY: shore-world shore-windows
shore-world:
	$(CXX) $(SHORE_FLAGS) -fPIC -fvisibility=hidden zenith_world_v2.cpp -o "$(OUT)/libp18_shore_world.so"
shore-windows:
	"$(MINGW_BIN)/i686-w64-mingw32-g++-posix" $(SHORE_FLAGS) -msse2 -mfpmath=sse -static -s -Wl,--no-insert-timestamp zenith_world_v2.cpp -o "$(OUT)/p18_shore_i686.dll"
	"$(MINGW_BIN)/x86_64-w64-mingw32-g++-posix" $(SHORE_FLAGS) -static -s -Wl,--no-insert-timestamp zenith_world_v2.cpp -o "$(OUT)/p18_shore_x64.dll"
