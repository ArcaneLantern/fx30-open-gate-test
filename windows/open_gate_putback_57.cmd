@echo off
rem FX30 (firmware 6.01): put the four 5.7K steps back to stock.
rem WRITES into the camera's memory (not firmware, not settings). A cold boot (battery out for 10 seconds) returns it to stock; whether the power switch alone does on the FX30 is not known.
rem Its last step (UC16) looks at one setting that the camera SAVES, which the 5.7K step of kits before 1.1 left at 3, and puts it back to 0 (README, The saved 5.7K setting).
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Python environment missing: run setup.cmd first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -I -B "tools\camera_tests\CT6_memory_read_check\fx30_apply.py" putback --57 %*
echo.
pause
