#!/bin/sh
# Only compiles the authored address probe, preferring system -m32 or an explicitly provided private Debian multilib root.
set -eu
: "${OUT:?choose output directory}"
cc="${CC:-gcc}"
r="${P18_I386_SYSROOT:-}"

if [ -z "$r" ]; then
    probe="$OUT/.p18_m32_probe"
    if printf 'int main(void){return 0;}\n' | "$cc" -m32 -x c - -o "$probe" 2>/dev/null; then
        rm -f "$probe"
        exec "$cc" -m32 -std=c11 -O2 -Wall -Wextra -Werror address32_linux.c -o "$OUT/address32-linux"
    fi
    rm -f "$probe"
    printf 'build32_probe.sh: system "%s -m32" toolchain is unavailable and P18_I386_SYSROOT is unset.\n' "$cc" >&2
    printf 'build32_probe.sh: install 32-bit multilib libc (e.g. gcc-multilib / libc6-dev-i386) or set P18_I386_SYSROOT.\n' >&2
    exit 1
fi

has_gcc32() {
    [ -f "$1/crtbeginT.o" ] && [ -f "$1/libgcc.a" ] && [ -f "$1/libgcc_eh.a" ] && [ -f "$1/crtend.o" ]
}

g=""
cc_major=$("$cc" -dumpversion 2>/dev/null | cut -d. -f1 || true)
if [ -n "$cc_major" ] && has_gcc32 "$r/usr/lib/gcc/x86_64-linux-gnu/$cc_major/32"; then
    g="$r/usr/lib/gcc/x86_64-linux-gnu/$cc_major/32"
else
    for cand in "$r"/usr/lib/gcc/x86_64-linux-gnu/*/32; do
        if has_gcc32 "$cand"; then
            g="$cand"
            break
        fi
    done
fi

l="$r/usr/lib32"
if [ -z "$g" ]; then
    printf 'build32_probe.sh: no valid 32-bit GCC multilib directory found under %s/usr/lib/gcc/x86_64-linux-gnu/*/32\n' "$r" >&2
    exit 1
fi
if [ ! -f "$l/crt1.o" ] || [ ! -f "$l/crti.o" ] || [ ! -f "$l/libc.a" ] || [ ! -f "$l/crtn.o" ]; then
    printf 'build32_probe.sh: missing 32-bit libc runtime files (crt1.o/crti.o/libc.a/crtn.o) in %s\n' "$l" >&2
    exit 1
fi

"$cc" -m32 -std=c11 -O2 -Wall -Wextra -Werror -fno-pie -I"$r/usr/include/x86_64-linux-gnu" \
 -I/usr/include/x86_64-linux-gnu -c address32_linux.c -o "$OUT/address32.o"
"$cc" -m32 -nostdlib -static -no-pie "$l/crt1.o" "$l/crti.o" "$g/crtbeginT.o" "$OUT/address32.o" \
 -Wl,--start-group "$l/libc.a" "$g/libgcc.a" "$g/libgcc_eh.a" -Wl,--end-group "$g/crtend.o" "$l/crtn.o" \
 -o "$OUT/address32-linux"
