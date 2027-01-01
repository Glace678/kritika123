# 【模块职责】构建原生物理动态库和配套回归入口。
# 【上游入口与下游输出】make all ultra OUT=/独立目录，产物只落 OUT。
# 【线程模型与不变量】回滚相关单元均禁止收缩、快速数学与浮点重排。
# 【安全修改指南（供人类与轻量 AI 阅读）】变更编译选项后复跑 check、ultra 和三进程复核。
CXX ?= g++
OUT ?= .
CXXFLAGS ?= -O3 -std=c++20 -Wall -Wextra -Werror -fPIC
STRICT = -ffp-contract=off -fno-fast-math -fno-associative-math
SRC = world.cpp convex.cpp
CORE = ../zenith/physics/contact.hpp contact_frame.hpp surface_frame.hpp
CORE += ../zenith/physics/rotation.hpp ../zenith/physics/vectors.hpp
CORE += ../zenith/physics/water_wide.hpp ../zenith/physics/manifold.hpp
CORE += zenith_wading_types.h ../zenith/physics/wading_force.hpp ../zenith/physics/wading_path.hpp
CORE += ../zenith/physics/shallow_water.hpp ../zenith/physics/water_flux.hpp zenith_bridge.h
HDR = kritika_phys_next.h kritika_phys_next_declarations.h math3.hpp rigid.hpp rigid_broadphase.hpp $(CORE)
ULTRA = ultra.cpp convex.cpp zenith_bridge.cpp zenith_arena.cpp zenith_slice.cpp zenith_motion.cpp
ULTRA += zenith_sweep.cpp zenith_camera.cpp zenith_fabric.cpp zenith_pose.cpp
CORE += zenith_pose_types.h ../zenith/physics/pose_response.hpp
CORE += zenith_fabric_types.h ../zenith/physics/fabric_solver.hpp
CORE += ../zenith/physics/material_rods.hpp ../zenith/physics/swept_body.hpp ../zenith/physics/fabric_rod_lanes.hpp
CAMERA = ../native_runtime_bridge/camera_director
CORE += $(CAMERA)/lens_query.hpp $(CAMERA)/geometry_tree.hpp
CORE += $(CAMERA)/caption_atlas.hpp $(CAMERA)/caption_grid.hpp $(CAMERA)/shot_duration.hpp
CORE += $(CAMERA)/motion_squad.hpp $(CAMERA)/coulomb_damage_hud.hpp $(CAMERA)/golden_direction.hpp
CORE += $(CAMERA)/dual_focus_framing.hpp $(CAMERA)/whisker_spring_arm.hpp
CORE += ../zenith/physics/sweep.hpp ../zenith/physics/convex_distance.hpp
CORE += ../zenith/physics/mesh_slice.hpp ../zenith/physics/cap_loops.hpp
CORE += ../zenith/physics/motion_math.hpp ../zenith/physics/ribbon.hpp
CORE += ../zenith/physics/arena.hpp ../zenith/physics/arena_motion.hpp ../zenith/physics/arena_frame.hpp
CORE += ../zenith/physics/duel_packet.hpp ../zenith/physics/duel_recorder.hpp
CORE += ../zenith/physics/duel_playback.hpp
# Match the native binary type to the host; never resolve an unrelated physics library from PATH.
ifeq ($(OS),Windows_NT)
PYTHON ?= python
BASIC_LIB = $(OUT)/kritika_phys_next.dll
ULTRA_LIB = $(OUT)/kritika_physics_next.dll
BASIC_LINK = "$(BASIC_LIB)"
ULTRA_LINK = "$(ULTRA_LIB)"
DLL_RUNTIME = -static
EXE_SUFFIX = .exe
MAKE_OUT = $(PYTHON) -c "from pathlib import Path; import sys; Path(sys.argv[1]).mkdir(parents=True, exist_ok=True)" "$(OUT)"
else
PYTHON ?= python3
BASIC_LIB = $(OUT)/libkritika_phys_next.so
ULTRA_LIB = $(OUT)/libkritika_physics_next.so
BASIC_LINK = -L"$(OUT)" -lkritika_phys_next -Wl,-rpath,'$$ORIGIN'
ULTRA_LINK = -L"$(OUT)" -lkritika_physics_next -Wl,-rpath,'$$ORIGIN'
MAKE_OUT = mkdir -p "$(OUT)"
endif
BENCHMARK_STEPS ?= 10000
all: $(BASIC_LIB) check
$(BASIC_LIB): $(SRC) $(HDR) basic_world_cloth.hpp
	$(MAKE_OUT)
	$(CXX) $(CXXFLAGS) $(STRICT) $(DLL_RUNTIME) -shared $(SRC) -o "$@"
check: check.cpp $(HDR) $(BASIC_LIB)
	$(CXX) $(CXXFLAGS) $(STRICT) check.cpp $(BASIC_LINK) -o "$(OUT)/check$(EXE_SUFFIX)"
	cd "$(OUT)" && ./check$(EXE_SUFFIX)
.PHONY: all check benchmark ultra ultra_check
benchmark: all
	$(PYTHON) kp.py --library "$(BASIC_LIB)" --output "$(OUT)/run" --steps $(BENCHMARK_STEPS)
ultra: $(ULTRA_LIB) ultra_check
$(ULTRA_LIB): $(ULTRA) ultra_room.hpp zenith_bridge.h zenith_exports.h ultra.h ultra_declarations.h ultra_common.hpp \
              water_projection.hpp solid.hpp solid_contacts.hpp solid_solver.hpp surface_frame.hpp \
              fracture.hpp textile.hpp scene_swing.hpp $(HDR) \
              ../zenith/physics/portable_bits.hpp
	$(MAKE_OUT)
	$(CXX) $(CXXFLAGS) $(STRICT) $(DLL_RUNTIME) -shared $(ULTRA) -o "$@"
ultra_check: ultra_check.cpp $(ULTRA_LIB)
	$(CXX) $(CXXFLAGS) $(STRICT) ultra_check.cpp $(ULTRA_LINK) -o "$(OUT)/ultra_check$(EXE_SUFFIX)"
	cd "$(OUT)" && ./ultra_check$(EXE_SUFFIX) 1000
PROJECTION_TEST = ../tools/zenith_physics_tests/projection_check.cpp
.PHONY: projection_check
projection_check: $(PROJECTION_TEST) water_projection.hpp $(HDR)
	$(MAKE_OUT)
	$(CXX) $(CXXFLAGS) $(STRICT) -frounding-math $< -o "$(OUT)/water_projection"
	"$(OUT)/water_projection"
	$(CXX) $(CXXFLAGS) $(STRICT) -frounding-math -DZENITH_FORCE_SCALAR $< -o "$(OUT)/water_scalar"
	"$(OUT)/water_scalar"

# One executable keeps the historical default checks and the optional scalar/AVX2 matrix.
ifeq ($(OS),Windows_NT)
L160_LOADER = -lshell32
else
L160_LOADER = -ldl
endif
L160_EXE = $(OUT)/l160_determinism$(EXE_SUFFIX)
$(L160_EXE): l160_simd_determinism_test.cpp l160_numeric_sweep.hpp l160_fabric_replay.hpp convex.cpp $(HDR)
	$(MAKE_OUT)
	$(CXX) $(CXXFLAGS) $(STRICT) $< convex.cpp $(L160_LOADER) -o "$@"
.PHONY: l160_check
l160_check: $(L160_EXE)
	cd "$(OUT)" && ./l160_determinism$(EXE_SUFFIX)
	cd "$(OUT)" && ./l160_determinism$(EXE_SUFFIX) --matrix

include authored_scene.mk

include motion_match.mk

include prop_section.mk

include pose_timebox.mk

include shore_world.mk
include camera_gallery.mk
