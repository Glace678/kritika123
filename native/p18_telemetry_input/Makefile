# Standalone, foreground-only application APIs. Build with -j2 at most.
CXX ?= g++
OUT ?= .
SOURCES = telemetry.cpp foreground_mouse.cpp l170_macro_witness.cpp l170_focus_guard.cpp l170_pacing_histogram.cpp
HEADERS = telemetry.h l170_macro_witness.h l170_sha256.h l170_focus_guard.h l170_monotonic_clock.h l170_pacing_histogram.h
FLAGS = -std=c++20 -O2 -Wall -Wextra -Werror -pthread
.PHONY: all
all: $(OUT)/libp18_telemetry_input.so $(OUT)/p18_telemetry_i686.dll $(OUT)/p18_telemetry_x64.dll $(OUT)/pacing-witness $(OUT)/l170-macro-witness-test $(OUT)/l170-pacing-selftest
$(OUT)/libp18_telemetry_input.so: $(SOURCES) $(HEADERS)
	$(CXX) $(FLAGS) -shared -fPIC -fvisibility=hidden $(SOURCES) -o "$@"
$(OUT)/p18_telemetry_i686.dll: $(SOURCES) $(HEADERS)
	"$(MINGW_BIN)/i686-w64-mingw32-g++-posix" $(FLAGS) -shared -static -s -Wl,--no-insert-timestamp $(SOURCES) -luser32 -o "$@"
$(OUT)/p18_telemetry_x64.dll: $(SOURCES) $(HEADERS)
	"$(MINGW_BIN)/x86_64-w64-mingw32-g++-posix" $(FLAGS) -shared -static -s -Wl,--no-insert-timestamp $(SOURCES) -luser32 -o "$@"
$(OUT)/pacing-witness: $(SOURCES) $(HEADERS) pacing_witness.cpp
	$(CXX) $(FLAGS) $(SOURCES) pacing_witness.cpp -o "$@"
$(OUT)/l170-macro-witness-test: $(SOURCES) $(HEADERS) l170_macro_witness_test.cpp
	$(CXX) $(FLAGS) $(SOURCES) l170_macro_witness_test.cpp -o "$@"
$(OUT)/l170-macro-witness-tsan: $(SOURCES) $(HEADERS) l170_macro_witness_test.cpp
	$(CXX) $(FLAGS) -fsanitize=thread -fno-omit-frame-pointer -g $(SOURCES) l170_macro_witness_test.cpp -o "$@"
$(OUT)/l170-focus-probe: $(SOURCES) $(HEADERS) l170_focus_probe.cpp
	$(CXX) $(FLAGS) $(SOURCES) l170_focus_probe.cpp -o "$@"
$(OUT)/l170-pacing-selftest: $(SOURCES) $(HEADERS) l170_pacing_selftest.cpp
	$(CXX) $(FLAGS) $(SOURCES) l170_pacing_selftest.cpp -o "$@"
