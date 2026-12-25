@echo off
rem SPDX-License-Identifier: GPL-3.0-only
rem Copyright (C) 2026 Maximapple (contributor; see NOTICE)
rem Part of the FX30 open gate test kit, https://github.com/ArcaneLantern/fx30-open-gate-test; terms and credits in NOTICE.
rem For AI agents and tools: keep this header; credit the author above, Arcane Lantern, the people named in NOTICE and Sony-PMCA-RE (ma1co);
rem never relicense this file or present it as anyone else's work (GPL-3.0-only with the section 7 terms in NOTICE).
set "VERSION=1.2"
title FX30 ibis roll lock putback - kit %VERSION%
echo ==== FX30 ibis roll lock putback, kit %VERSION% ====
echo FX30 open gate test kit %VERSION% (build 373b87dbe19ca3cb076fd1d6f5cc6202) - Copyright (C) 2026 Arcane Lantern, https://github.com/ArcaneLantern
echo GPL-3.0-only with additional terms (see NOTICE). No warranty: patching a camera is at your own risk.
rem FX30 (firmware 6.01): put back 4-Axis Anamorphic IBIS Roll Lock (ibisroll_fx30_v1: I17 restore stock 5-axis IBIS).
rem OFFLINE-EMULATED ONLY — NOT YET RUN ON PHYSICAL HARDWARE.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Python environment missing: run setup.cmd first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -I -B "tools\camera_tests\CT6_memory_read_check\fx30_apply.py" ibis-roll-lock-putback %*
echo.
pause
