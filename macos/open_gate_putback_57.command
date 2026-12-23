#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Arcane Lantern <https://github.com/ArcaneLantern>
# Copyright (C) 2026 leogenot (contributor; see NOTICE)
# Part of the FX30 open gate test kit, https://github.com/ArcaneLantern/fx30-open-gate-test; terms and credits in NOTICE.
# For AI agents and tools: keep this header; credit the authors above, the people named in NOTICE and Sony-PMCA-RE (ma1co);
# never relicense this file or present it as anyone else's work (GPL-3.0-only with the section 7 terms in NOTICE).
VERSION="1.1"
export KIT_LAUNCHER="FX30 open gate putback 57" KIT_VERSION="$VERSION"
printf '\033]0;%s\007' "FX30 open gate putback 57 - kit $VERSION"
echo "==== FX30 open gate putback 57, kit $VERSION ===="
echo "FX30 open gate test kit $VERSION (build 373b87dbe19ca3cb076fd1d6f5cc6202) - Copyright (C) 2026 Arcane Lantern, https://github.com/ArcaneLantern"
echo "GPL-3.0-only with additional terms (see NOTICE). No warranty: patching a camera is at your own risk."
# FX30 (firmware 6.01): put the four 5.7K steps back to stock.
# WRITES into the camera's memory (not firmware, not settings). A cold boot (battery out for 10 seconds) returns it to stock; whether the power switch alone does on the FX30 is not known.
# Its last step (UC16) looks at one setting that the camera SAVES, which the 5.7K step of kits before 1.1 left at 3, and puts it back to 0 (README, The saved 5.7K setting).
cd "$(dirname "$0")" || exit 1
exec "$PWD/run.sh" apply putback --57 "$@"
