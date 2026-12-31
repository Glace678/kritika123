# Independent 2-lane authored runtime only. Make -j2 is sufficient.
CXX ?= g++
FLAGS = -std=c++20 -O2 -Wall -Wextra -Werror -ffp-contract=off -pthread
OUT ?= .
SRC = arena_api.cpp address.cpp
HEAD = address_api.h arena_api.h arena.hpp deque.hpp lanes.hpp ../../zenith/audio/p18_geometry.hpp
.PHONY: native windows
native: $(OUT)/libp18_fiber_arena.so
windows: $(OUT)/p18_fiber_arena_i686.dll $(OUT)/p18_fiber_arena_x64.dll
$(OUT)/libp18_fiber_arena.so: $(SRC) $(HEAD)
	$(CXX) $(FLAGS) -fPIC -shared -fvisibility=hidden $(SRC) -o "$@"
$(OUT)/p18_fiber_arena_i686.dll: $(SRC) $(HEAD)
	"$(MINGW_BIN)/i686-w64-mingw32-g++-posix" $(FLAGS) -static -shared -Wl,--no-insert-timestamp $(SRC) -lpsapi -o "$@"
$(OUT)/p18_fiber_arena_x64.dll: $(SRC) $(HEAD)
	"$(MINGW_BIN)/x86_64-w64-mingw32-g++-posix" $(FLAGS) -static -shared -Wl,--no-insert-timestamp $(SRC) -lpsapi -o "$@"

WRAP = -Wl,--wrap=malloc,--wrap=calloc,--wrap=realloc,--wrap=free,--wrap=aligned_alloc,--wrap=posix_memalign
.PHONY: measure contract-test
measure: $(OUT)/job-witness $(OUT)/job-tsan $(OUT)/l169-contract-test $(OUT)/address32-linux
contract-test: $(OUT)/l169-contract-test
	"$(OUT)/l169-contract-test"
$(OUT)/job-witness: $(SRC) $(HEAD) witness.cpp malloc_witness.cpp
	$(CXX) $(FLAGS) -Wno-mismatched-new-delete $(SRC) witness.cpp malloc_witness.cpp $(WRAP) -o "$@"
$(OUT)/l169-contract-test: $(SRC) $(HEAD) l169_contract_test.cpp malloc_witness.cpp
	$(CXX) $(FLAGS) -Wno-mismatched-new-delete $(SRC) l169_contract_test.cpp malloc_witness.cpp $(WRAP) -o "$@"
$(OUT)/job-tsan: $(SRC) $(HEAD) witness.cpp
	$(CXX) $(FLAGS) -Wno-error=tsan -DP18_NO_METER -O1 -g -fsanitize=thread -fno-omit-frame-pointer $(SRC) witness.cpp -o "$@"
$(OUT)/address32-linux: address32_linux.c build32_probe.sh
	OUT="$(OUT)" ./build32_probe.sh
