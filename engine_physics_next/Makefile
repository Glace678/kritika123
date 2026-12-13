CXX ?= g++
CXXFLAGS := -O3 -std=c++20 -Wall -Wextra -Werror -ffp-contract=off -fPIC
SRC = world.cpp convex.cpp
HDR = kritika_phys_next.h math3.hpp rigid.hpp
all: libkritika_phys_next.so check
libkritika_phys_next.so: $(SRC) $(HDR)
	$(CXX) $(CXXFLAGS) -shared $(SRC) -o $@
check: check.cpp $(HDR) libkritika_phys_next.so
	$(CXX) $(CXXFLAGS) check.cpp -L. -lkritika_phys_next -Wl,-rpath,'$$ORIGIN' -o $@
	./check
.PHONY: all check benchmark
benchmark: all
	python3 kp.py --output run
