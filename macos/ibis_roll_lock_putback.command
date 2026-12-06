#!/bin/bash
# FX30 (firmware 6.01): put back 4-Axis Anamorphic IBIS Roll Lock (ibisroll_fx30_v1: I17 restore stock 5-axis IBIS).
# OFFLINE-EMULATED ONLY — NOT YET RUN ON PHYSICAL HARDWARE.
cd "$(dirname "$0")" || exit 1
exec "$PWD/run.sh" apply ibis-roll-lock-putback "$@"
