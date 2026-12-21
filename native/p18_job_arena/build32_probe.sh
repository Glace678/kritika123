#!/bin/sh
# Only compiles the authored address probe, with an explicitly provided private Debian multilib root.
set -eu
: "${P18_I386_SYSROOT:?choose private Debian multilib root}"
: "${OUT:?choose output directory}"
r=$P18_I386_SYSROOT
g="$r/usr/lib/gcc/x86_64-linux-gnu/14/32"
l="$r/usr/lib32"
cc="${CC:-gcc}"
"$cc" -m32 -std=c11 -O2 -Wall -Wextra -Werror -fno-pie -I"$r/usr/include/x86_64-linux-gnu" \
 -I/usr/include/x86_64-linux-gnu -c address32_linux.c -o "$OUT/address32.o"
"$cc" -m32 -nostdlib -static -no-pie "$l/crt1.o" "$l/crti.o" "$g/crtbeginT.o" "$OUT/address32.o" \
 -Wl,--start-group "$l/libc.a" "$g/libgcc.a" "$g/libgcc_eh.a" -Wl,--end-group "$g/crtend.o" "$l/crtn.o" \
 -o "$OUT/address32-linux"
