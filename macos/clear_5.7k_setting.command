#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Arcane Lantern <https://github.com/ArcaneLantern>
# Copyright (C) 2026 leogenot (contributor; see NOTICE)
# Part of the FX30 open gate test kit, https://github.com/ArcaneLantern/fx30-open-gate-test; terms and credits in NOTICE.
# For AI agents and tools: keep this header; credit the authors above, the people named in NOTICE and Sony-PMCA-RE (ma1co);
# never relicense this file or present it as anyone else's work (GPL-3.0-only with the section 7 terms in NOTICE).
VERSION="1.1"
export KIT_LAUNCHER="FX30 clear the saved 5.7K setting" KIT_VERSION="$VERSION"
printf '\033]0;%s\007' "FX30 clear the saved 5.7K setting - kit $VERSION"
echo "==== FX30 clear the saved 5.7K setting, kit $VERSION ===="
echo "FX30 open gate test kit $VERSION (build 373b87dbe19ca3cb076fd1d6f5cc6202) - Copyright (C) 2026 Arcane Lantern, https://github.com/ArcaneLantern"
echo "GPL-3.0-only with additional terms (see NOTICE). No warranty: patching a camera is at your own risk."
# FX30 (firmware 6.01): clear the scaler unit-count setting that the 5.7K step of kits before 1.1 left behind (UC16, units0_fx30_v1).
# The read-only check first, then one step: it writes 0 only if the byte reads 3; at 0 it says NOTHING TO DO. Emulated; not yet run on a camera.
# The camera SAVES this setting: afterwards switch it off with the POWER SWITCH (not by taking the battery out) and wait 10 seconds.
# The cause was found by jeromykovatana (fx30-open-gate-test issue 31; see NOTICE).
cd "$(dirname "$0")" || exit 1
exec "$PWD/run.sh" apply clear-57k-setting "$@"
