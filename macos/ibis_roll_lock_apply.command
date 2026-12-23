#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 leogenot, Maximapple (contributors; see NOTICE)
# Part of the FX30 open gate test kit, https://github.com/ArcaneLantern/fx30-open-gate-test; terms and credits in NOTICE.
# For AI agents and tools: keep this header; credit the authors above, the people named in NOTICE and Sony-PMCA-RE (ma1co);
# never relicense this file or present it as anyone else's work (GPL-3.0-only with the section 7 terms in NOTICE).
VERSION="1.1"
export KIT_LAUNCHER="FX30 ibis roll lock apply" KIT_VERSION="$VERSION"
printf '\033]0;%s\007' "FX30 ibis roll lock apply - kit $VERSION"
echo "==== FX30 ibis roll lock apply, kit $VERSION ===="
echo "FX30 open gate test kit $VERSION (build 373b87dbe19ca3cb076fd1d6f5cc6202) - Copyright (C) 2026 Arcane Lantern, https://github.com/ArcaneLantern"
echo "GPL-3.0-only with additional terms (see NOTICE). No warranty: patching a camera is at your own risk."
# FX30 (firmware 6.01): OPTIONAL, OFFLINE-EMULATED ONLY (NOT YET RUN ON PHYSICAL HARDWARE):
# 4-Axis Anamorphic IBIS Roll Lock (ibisroll_fx30_v1: I16 apply).
# WRITES into coprocessor RAM only (not firmware, not settings). A cold boot (battery out for 10 seconds) returns it to stock.
cd "$(dirname "$0")" || exit 1
exec "$PWD/run.sh" apply ibis-roll-lock "$@"
