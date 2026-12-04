#!/bin/bash
# FX30 (firmware 6.01): READ-ONLY check (E15) for ddxbase_fx30_v1 (open-gate dead/hot-pixel fix). Zero writes.
cd "$(dirname "$0")" || exit 1
exec "$PWD/run.sh" apply ddxbase-check "$@"
