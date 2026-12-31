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

# Run with a Windows i686 C++ cross compiler, e.g. make win32-queue-witness WIN32_CXX=i686-w64-mingw32-clang++.
WIN32_CXX ?= i686-w64-mingw32-g++
WIN32_WRAP = -Wl,--wrap=malloc,--wrap=calloc,--wrap=realloc,--wrap=free,--wrap=_aligned_malloc,--wrap=_aligned_free
.PHONY: win32-queue-witness
win32-queue-witness: $(OUT)/job-witness-i686.exe
$(OUT)/job-witness-i686.exe: $(SRC) $(HEAD) witness.cpp malloc_witness.cpp
	"$(WIN32_CXX)" $(FLAGS) -static $(SRC) witness.cpp malloc_witness.cpp $(WIN32_WRAP) -lpsapi -o "$@"

# x86 Native Tools Command Prompt: mingw32-make msvc-win32-queue-witness OUT=D:/path/to/empty/dir
# /MTd observes this executable's own debug CRT. C4324 describes intentional alignas(64) padding.
.PHONY: msvc-win32-queue-witness
msvc-win32-queue-witness: $(OUT)/job-witness-msvc-x86.exe
# Git-for-Windows sh must pass slash-prefixed Microsoft flags through literally.
$(OUT)/job-witness-msvc-x86.exe: export MSYS2_ARG_CONV_EXCL := *
$(OUT)/job-witness-msvc-x86.exe: $(SRC) $(HEAD) witness.cpp malloc_witness_msvc.cpp
	cl /nologo /std:c++20 /utf-8 /EHsc /O2 /MTd /D_DEBUG /W4 /WX /wd4324 /Fo"$(abspath $(OUT))/" /Fe:"$(abspath $@)" $(SRC) witness.cpp malloc_witness_msvc.cpp /link /MACHINE:X86 psapi.lib

WRAP = -Wl,--wrap=malloc,--wrap=calloc,--wrap=realloc,--wrap=free,--wrap=aligned_alloc,--wrap=posix_memalign
.PHONY: measure stress sanitize contract-test
measure: $(OUT)/job-witness $(OUT)/job-tsan $(OUT)/job-asan-ubsan $(OUT)/l169_abi_laa_test $(OUT)/l169-contract-test $(OUT)/address32-linux
stress: $(OUT)/l169-stress $(OUT)/l169-stress-tsan $(OUT)/l169-stress-asan
sanitize: $(OUT)/job-asan-ubsan $(OUT)/l169_abi_laa_test
contract-test: $(OUT)/l169-contract-test
	"$(OUT)/l169-contract-test"
$(OUT)/job-witness: $(SRC) $(HEAD) witness.cpp malloc_witness.cpp
	mkdir -p "$(@D)"
	$(CXX) $(FLAGS) -Wno-mismatched-new-delete $(SRC) witness.cpp malloc_witness.cpp $(WRAP) -o "$@"
$(OUT)/l169-contract-test: $(SRC) $(HEAD) l169_contract_test.cpp malloc_witness.cpp
	$(CXX) $(FLAGS) -Wno-mismatched-new-delete $(SRC) l169_contract_test.cpp malloc_witness.cpp $(WRAP) -o "$@"
$(OUT)/job-tsan: $(SRC) $(HEAD) witness.cpp
	mkdir -p "$(@D)"
	$(CXX) $(FLAGS) -Wno-error=tsan -DP18_NO_METER -O1 -g -fsanitize=thread -fno-omit-frame-pointer $(SRC) witness.cpp -o "$@"
$(OUT)/job-asan-ubsan: $(SRC) $(HEAD) witness.cpp
	mkdir -p "$(@D)"
	$(CXX) $(FLAGS) -DP18_NO_METER -O1 -g -fsanitize=address,undefined -fno-omit-frame-pointer $(SRC) witness.cpp -o "$@"
$(OUT)/l169_abi_laa_test: address.cpp address_api.h arena_api.h l169_abi_laa_test.cpp
	mkdir -p "$(@D)"
	$(CXX) $(FLAGS) -O1 -g -fsanitize=address,undefined -fno-omit-frame-pointer address.cpp l169_abi_laa_test.cpp -o "$@"
$(OUT)/l169-stress: deque.hpp lanes.hpp l169_stress_test.cpp
	mkdir -p "$(@D)"
	$(CXX) $(FLAGS) l169_stress_test.cpp -o "$@"
$(OUT)/l169-stress-tsan: deque.hpp lanes.hpp l169_stress_test.cpp
	mkdir -p "$(@D)"
	$(CXX) $(FLAGS) -O1 -g -fsanitize=thread -fno-omit-frame-pointer l169_stress_test.cpp -o "$@"
$(OUT)/l169-stress-asan: deque.hpp lanes.hpp l169_stress_test.cpp
	mkdir -p "$(@D)"
	$(CXX) $(FLAGS) -O1 -g -fsanitize=address,undefined -fno-omit-frame-pointer l169_stress_test.cpp -o "$@"
$(OUT)/address32-linux: address32_linux.c build32_probe.sh
	OUT="$(OUT)" ./build32_probe.sh
ifneq ($(OUT),.)
.PHONY: job-witness job-tsan l169-stress l169-stress-tsan l169-stress-asan
job-witness: $(OUT)/job-witness
job-tsan: $(OUT)/job-tsan
l169-stress: $(OUT)/l169-stress
l169-stress-tsan: $(OUT)/l169-stress-tsan
l169-stress-asan: $(OUT)/l169-stress-asan
endif


.PHONY: test-asan test-debug-poison
test-asan: $(OUT)/l169-arena-uaf-asan
	"$(OUT)/l169-arena-uaf-asan"
test-debug-poison: $(OUT)/l169-arena-uaf-debug
	"$(OUT)/l169-arena-uaf-debug"
$(OUT)/l169-arena-uaf-asan: $(SRC) $(HEAD) l169_arena_uaf_test.cpp
	$(CXX) $(FLAGS) -O1 -g -fsanitize=address,undefined -fno-omit-frame-pointer $(SRC) l169_arena_uaf_test.cpp -o "$@"
$(OUT)/l169-arena-uaf-debug: $(SRC) $(HEAD) l169_arena_uaf_test.cpp
	$(CXX) $(FLAGS) -O1 -g -DP18_ARENA_DEBUG_POISON $(SRC) l169_arena_uaf_test.cpp -o "$@"
