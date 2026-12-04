#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# Pass a new output directory, preferably outside the contribution tree.
# Produces libJit_fx30_L41.so (apply) and libJit_fx30_L42.so (putback).
set -eu
if [ "$#" -ne 1 ]; then echo 'usage: sh build.sh NEW_OUTPUT_DIRECTORY' >&2; exit 2; fi
src=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
zig_path=$(command -v "${ZIG:-zig}")
[ "$("$zig_path" version)" = 0.17.1 ] || { echo 'zig 0.17.1 required' >&2; exit 1; }
mkdir -- "$1"
cd -- "$1"
out=$(pwd)
mkdir intermediates
cd intermediates
export LC_ALL=C TMPDIR="$PWD" ZIG_GLOBAL_CACHE_DIR="$PWD/cache/global" ZIG_LOCAL_CACHE_DIR="$PWD/cache/local"
cat > sencore_stub.c <<'EOF'
unsigned long _Z9dmm_allocjPj(unsigned int s, unsigned int *h){(void)s;(void)h;return 0;}
unsigned long _Z8dmm_freej(unsigned int h){(void)h;return 0;}
unsigned int sen_dma_transfer(unsigned int d, unsigned long s, unsigned long dst, unsigned int sz){(void)d;(void)s;(void)dst;(void)sz;return 0;}
EOF
"$zig_path" cc -target aarch64-linux-gnu -shared -fPIC -nostdlib \
  -Wl,--build-id=none -Wl,-soname,libsencore.so sencore_stub.c -o libsencore.so
for level in 41 42; do
  "$zig_path" cc -target aarch64-linux-gnu -shared -fPIC -O2 -s -nostdlib \
    -ffreestanding -fno-builtin -fno-stack-protector -fno-asynchronous-unwind-tables \
    -Wall -Wextra -Werror -DLEVEL="$level" -Wl,--build-id=none -Wl,--no-undefined \
    -Wl,-z,now -Wl,-z,max-page-size=4096 -Wl,-soname,libJit.so \
    "$src/src/fx30_1080pos.c" libsencore.so -o "$out/libJit_fx30_L$level.so"
done
