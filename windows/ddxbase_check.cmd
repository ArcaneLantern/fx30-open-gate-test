@echo off
rem FX30 (firmware 6.01): READ-ONLY check (E15) for ddxbase_fx30_v1 (open-gate dead/hot-pixel fix). Zero writes.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Python environment missing: run setup.cmd first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -I -B "tools\camera_tests\CT6_memory_read_check\fx30_apply.py" ddxbase-check %*
echo.
pause
