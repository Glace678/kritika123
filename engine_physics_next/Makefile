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
HDR = kritika_phys_next.h kritika_phys_next_declarations.h math3.hpp rigid.hpp $(CORE)
ULTRA = ultra.cpp convex.cpp zenith_bridge.cpp zenith_arena.cpp zenith_slice.cpp zenith_motion.cpp
ULTRA += zenith_sweep.cpp zenith_camera.cpp zenith_fabric.cpp zenith_pose.cpp
CORE += zenith_pose_types.h ../zenith/physics/pose_response.hpp
CORE += zenith_fabric_types.h ../zenith/physics/fabric_solver.hpp
CORE += ../zenith/physics/material_rods.hpp ../zenith/physics/swept_body.hpp ../zenith/physics/fabric_rod_lanes.hpp
CAMERA = ../native_runtime_bridge/camera_director
CORE += $(CAMERA)/lens_query.hpp $(CAMERA)/geometry_tree.hpp
CORE += $(CAMERA)/caption_atlas.hpp $(CAMERA)/shot_duration.hpp
CORE += $(CAMERA)/motion_squad.hpp $(CAMERA)/coulomb_damage_hud.hpp $(CAMERA)/golden_direction.hpp
CORE += $(CAMERA)/dual_focus_framing.hpp $(CAMERA)/whisker_spring_arm.hpp
CORE += ../zenith/physics/sweep.hpp ../zenith/physics/convex_distance.hpp
CORE += ../zenith/physics/mesh_slice.hpp ../zenith/physics/cap_loops.hpp
CORE += ../zenith/physics/motion_math.hpp ../zenith/physics/ribbon.hpp
CORE += ../zenith/physics/arena.hpp ../zenith/physics/arena_motion.hpp ../zenith/physics/arena_frame.hpp
CORE += ../zenith/physics/duel_packet.hpp ../zenith/physics/duel_recorder.hpp
CORE += ../zenith/physics/duel_playback.hpp
BASIC_LIB = $(OUT)/libkritika_phys_next.so
ULTRA_LIB = $(OUT)/libkritika_physics_next.so
all: $(BASIC_LIB) check
$(BASIC_LIB): $(SRC) $(HDR)
	mkdir -p "$(OUT)"
	$(CXX) $(CXXFLAGS) $(STRICT) -shared $(SRC) -o $@
check: check.cpp $(HDR) $(BASIC_LIB)
	$(CXX) $(CXXFLAGS) $(STRICT) check.cpp -L$(OUT) -lkritika_phys_next -Wl,-rpath,'$$ORIGIN' -o $(OUT)/check
	$(OUT)/check
.PHONY: all check benchmark ultra ultra_check
benchmark: all
	python3 kp.py --library "$(BASIC_LIB)" --output "$(OUT)/run"
ultra: $(ULTRA_LIB) ultra_check
$(ULTRA_LIB): $(ULTRA) zenith_bridge.h zenith_exports.h ultra.h ultra_declarations.h ultra_common.hpp \
              water_projection.hpp solid.hpp surface_frame.hpp fracture.hpp textile.hpp scene_swing.hpp $(HDR) \
              ../zenith/physics/portable_bits.hpp
	mkdir -p "$(OUT)"
	$(CXX) $(CXXFLAGS) $(STRICT) -shared $(ULTRA) -o $@
ultra_check: ultra_check.cpp $(ULTRA_LIB)
	$(CXX) $(CXXFLAGS) $(STRICT) ultra_check.cpp -L$(OUT) -lkritika_physics_next -Wl,-rpath,'$$ORIGIN' -o $(OUT)/ultra_check
	$(OUT)/ultra_check 1000
PROJECTION_TEST = ../tools/zenith_physics_tests/projection_check.cpp
.PHONY: projection_check
projection_check: $(PROJECTION_TEST) water_projection.hpp $(HDR)
	mkdir -p "$(OUT)"
	$(CXX) $(CXXFLAGS) $(STRICT) -frounding-math $< -o "$(OUT)/water_projection"
	"$(OUT)/water_projection"
	$(CXX) $(CXXFLAGS) $(STRICT) -frounding-math -DZENITH_FORCE_SCALAR $< -o "$(OUT)/water_scalar"
	"$(OUT)/water_scalar"

include authored_scene.mk

include motion_match.mk

include prop_section.mk

include pose_timebox.mk

include shore_world.mk
include camera_gallery.mk
