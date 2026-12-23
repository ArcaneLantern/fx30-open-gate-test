#!/bin/bash
# FX30 (firmware 6.01): put the four 5.7K steps back to stock.
# WRITES into the camera's memory (not firmware, not settings). A cold boot (battery out for 10 seconds) returns it to stock; whether the power switch alone does on the FX30 is not known.
# Its last step (UC16) looks at one setting that the camera SAVES, which the 5.7K step of kits before 1.1 left at 3, and puts it back to 0 (README, The saved 5.7K setting).
cd "$(dirname "$0")" || exit 1
exec "$PWD/run.sh" apply putback --57 "$@"
