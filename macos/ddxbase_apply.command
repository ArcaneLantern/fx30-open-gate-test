#!/bin/bash
# FX30 (firmware 6.01): OPTIONAL, OFFLINE-EMULATED ONLY (NOT YET RUN ON A PHYSICAL FX30):
# Open-gate dead/hot-pixel fix (ddxbase_fx30_v1: E15 read-only check, D16 42-word cave, E16 single atomic commit word).
# WRITES into the camera's RAM only (not firmware, not settings). A cold boot (battery out for 10 seconds) returns it to stock.
cd "$(dirname "$0")" || exit 1
exec "$PWD/run.sh" apply ddxbase "$@"
