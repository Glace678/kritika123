# 【模块职责】提供默认关闭的原创物理独立工具目标，保持旧 DLL 与 SO 不动。
# 【上游入口与下游输出】显式 make authored_scene；只在 OUT 生成单一符号库及依赖文件。
# 【线程模型与不变量】禁浮点收缩、重排和显式 SIMD；无主程序链接。
# 【安全修改指南】目前仅支持本机 Linux x86_64；不得从未经验证的目录加载产物。
AUTHORED_LIBRARY := $(OUT)/libkpu_authored_scene_v1.so
AUTHORED_FLAGS := -std=c++20 -O2 -Wall -Wextra -Werror -fPIC -fno-tree-vectorize
AUTHORED_FLAGS += -DZENITH_FORCE_SCALAR $(STRICT)
AUTHORED_INPUT := kpu_authored_scene_v1.cpp kpu_authored_scene_v1.h scene_swing_authored.hpp
AUTHORED_INPUT += kpu_authored_scene_v1.map kpu_authored_scene_layout.h Makefile authored_scene.mk

.PHONY: authored_scene authored_platform
authored_scene: $(AUTHORED_LIBRARY)

authored_platform:
	@case "$$(uname -s)-$$(uname -m)-$$($(CXX) -dumpmachine)" in \
	  Linux-x86_64-x86_64*-linux*) ;; \
	  *) echo "authored_scene: requires native Linux x86_64 + GNU-compatible compiler/linker" >&2; exit 2 ;; \
	esac

$(AUTHORED_LIBRARY): $(AUTHORED_INPUT) | authored_platform
	mkdir -p "$(OUT)"
	$(CXX) $(AUTHORED_FLAGS) -MMD -MP -MF "$(OUT)/kpu_authored_scene_v1.d" -MQ "$@" \
	  -shared kpu_authored_scene_v1.cpp -Wl,--version-script=kpu_authored_scene_v1.map -o "$@"

-include $(OUT)/kpu_authored_scene_v1.d
