CXX ?= g++
CXXFLAGS := -O3 -std=c++20 -Wall -Wextra -Werror -ffp-contract=off -fPIC
SRC = world.cpp convex.cpp
HDR = kritika_phys_next.h kritika_phys_next_declarations.h math3.hpp rigid.hpp
all: libkritika_phys_next.so check
libkritika_phys_next.so: $(SRC) $(HDR)
	$(CXX) $(CXXFLAGS) -shared $(SRC) -o $@
check: check.cpp $(HDR) libkritika_phys_next.so
	$(CXX) $(CXXFLAGS) check.cpp -L. -lkritika_phys_next -Wl,-rpath,'$$ORIGIN' -o $@
	./check
.PHONY: all check benchmark
benchmark: all
	python3 kp.py --output run

.PHONY: ultra
ultra: libkritika_physics_next.so ultra_check
libkritika_physics_next.so: ultra.cpp ultra.h ultra_declarations.h ultra_common.hpp solid.hpp fracture.hpp textile.hpp $(HDR) convex.cpp
	$(CXX) $(CXXFLAGS) -shared ultra.cpp convex.cpp -o $@
ultra_check: ultra_check.cpp libkritika_physics_next.so
	$(CXX) $(CXXFLAGS) ultra_check.cpp -L. -lkritika_physics_next -Wl,-rpath,'$$ORIGIN' -o $@
	./ultra_check 1000
