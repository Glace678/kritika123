# 从普通工程源码编译离线工具。调用 make -j2 -f p18_stage_tools.mk ...；不接游戏进程。
CXX?=g++
FLAGS=-std=c++20 -O3 -ffp-contract=off -fno-fast-math
.PHONY: stage-tools stage-tools-win
stage-tools: $(OUT)/chd_oracle $(OUT)/mip_bake $(EXT_OUT)
$(OUT)/chd_oracle: chd_oracle.cpp chd_hash.hpp chd_index.hpp chd_map.hpp
	$(CXX) $(FLAGS) chd_oracle.cpp -o "$@"
$(OUT)/mip_bake: mip_bake.cpp mip_blocks.hpp mip_kaiser.hpp mip_fit.hpp
	$(CXX) $(FLAGS) mip_bake.cpp -o "$@"
$(EXT_OUT): chd_crc.cpp chd_hash.hpp
	$(CXX) $(FLAGS) -fPIC -shared -I"$(PY_INCLUDE)" chd_crc.cpp -o "$@"
stage-tools-win: $(OUT)/mip_bake_win32.exe $(OUT)/mip_bake_win64.exe
$(OUT)/mip_bake_win32.exe: mip_bake.cpp mip_blocks.hpp mip_kaiser.hpp mip_fit.hpp
	"$(MINGW_BIN)/i686-w64-mingw32-g++-posix" $(FLAGS) -msse2 -mfpmath=sse -static -s -Wl,--no-insert-timestamp mip_bake.cpp -o "$@"
$(OUT)/mip_bake_win64.exe: mip_bake.cpp mip_blocks.hpp mip_kaiser.hpp mip_fit.hpp
	"$(MINGW_BIN)/x86_64-w64-mingw32-g++-posix" $(FLAGS) -static -s -Wl,--no-insert-timestamp mip_bake.cpp -o "$@"
