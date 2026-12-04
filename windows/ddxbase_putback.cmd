@echo off
rem FX30 (firmware 6.01): Put back ddxbase_fx30_v1 (E17 atomic commit word restored first, then D17 cave zeroed).
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Python environment missing: run setup.cmd first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -I -B "tools\camera_tests\CT6_memory_read_check\fx30_apply.py" ddxbase-putback %*
echo.
pause
