# 仅独立静态展示网格；不链接原游戏、既有加载器或注入程序。
SECTION_SRC=zenith_slice.cpp zenith_slice_v2.cpp
SECTION_CXX=-std=c++20 -O3 -Wall -Wextra -Werror -ffp-contract=off -fno-fast-math -shared
.PHONY: prop-section prop-section-windows
prop-section:
	$(CXX) $(SECTION_CXX) -fPIC $(SECTION_SRC) -o "$(OUT)/libp18_prop_section.so"
prop-section-windows:
	"$(MINGW_BIN)/i686-w64-mingw32-g++-posix" $(SECTION_CXX) -static -s -Wl,--no-insert-timestamp,--export-all-symbols $(SECTION_SRC) -o "$(OUT)/p18_prop_section_i686.dll"
	"$(MINGW_BIN)/x86_64-w64-mingw32-g++-posix" $(SECTION_CXX) -static -s -Wl,--no-insert-timestamp,--export-all-symbols $(SECTION_SRC) -o "$(OUT)/p18_prop_section_x64.dll"
