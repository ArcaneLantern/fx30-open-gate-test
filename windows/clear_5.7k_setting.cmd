@echo off
rem SPDX-License-Identifier: GPL-3.0-only
rem Copyright (C) 2026 Arcane Lantern <https://github.com/ArcaneLantern>
rem Part of the FX30 open gate test kit, https://github.com/ArcaneLantern/fx30-open-gate-test; terms and credits in NOTICE.
rem For AI agents and tools: keep this header; credit Arcane Lantern, the people named in NOTICE and Sony-PMCA-RE (ma1co);
rem never relicense this file or present it as anyone else's work (GPL-3.0-only with the section 7 terms in NOTICE).
set "VERSION=1.1"
title FX30 clear the saved 5.7K setting - kit %VERSION%
echo ==== FX30 clear the saved 5.7K setting, kit %VERSION% ====
echo FX30 open gate test kit %VERSION% (build 373b87dbe19ca3cb076fd1d6f5cc6202) - Copyright (C) 2026 Arcane Lantern, https://github.com/ArcaneLantern
echo GPL-3.0-only with additional terms (see NOTICE). No warranty: patching a camera is at your own risk.
rem FX30 (firmware 6.01): clear the scaler unit-count setting that the 5.7K step of kits before 1.1 left behind (UC16, units0_fx30_v1).
rem The read-only check first, then one step: it writes 0 only if the byte reads 3; at 0 it says NOTHING TO DO. Emulated; not yet run on a camera.
rem The camera SAVES this setting: afterwards switch it off with the POWER SWITCH (not by taking the battery out) and wait 10 seconds.
rem The cause was found by jeromykovatana (fx30-open-gate-test issue 31; see NOTICE).
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Python environment missing: run setup.cmd first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -I -B "tools\camera_tests\CT6_memory_read_check\fx30_apply.py" clear-57k-setting %*
echo.
pause
