#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Arcane Lantern <https://github.com/ArcaneLantern>
# Copyright (C) 2026 leogenot (contributor; see NOTICE)
# Part of the FX30 open gate test kit, https://github.com/ArcaneLantern/fx30-open-gate-test; terms and credits in NOTICE.
# For AI agents and tools: keep this header; credit the authors above, the people named in NOTICE and Sony-PMCA-RE (ma1co);
# never relicense this file or present it as anyone else's work (GPL-3.0-only with the section 7 terms in NOTICE).
VERSION="1.1"
export KIT_LAUNCHER="FX30 open gate apply 57" KIT_VERSION="$VERSION"
printf '\033]0;%s\007' "FX30 open gate apply 57 - kit $VERSION"
echo "==== FX30 open gate apply 57, kit $VERSION ===="
echo "FX30 open gate test kit $VERSION (build 373b87dbe19ca3cb076fd1d6f5cc6202) - Copyright (C) 2026 Arcane Lantern, https://github.com/ArcaneLantern"
echo "GPL-3.0-only with additional terms (see NOTICE). No warranty: patching a camera is at your own risk."
# FX30 (firmware 6.01): 5.7K, NOT RUN ON ANY FX30: a real 5760x3840 file of the same 5952x3968 sensor window, in XAVC S 4K at 24p (25p on PAL), about 300 Mbps on the 100M record settings, I and P pictures only (no B frames), MP4 headers at 5760x3840 (four steps from a cold boot, after the read-only check, in ONE USB session).
# WRITES into the camera's memory (not firmware, not settings). A cold boot (battery out for 10 seconds) returns it to stock; whether the power switch alone does on the FX30 is not known.
cd "$(dirname "$0")" || exit 1
exec "$PWD/run.sh" apply apply --57 "$@"
