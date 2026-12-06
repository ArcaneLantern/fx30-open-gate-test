@echo off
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
