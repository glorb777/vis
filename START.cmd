@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" launch.py
  pause
  exit /b
)
set "TASK_PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if not exist "%TASK_PY%" for /f "usebackq delims=" %%P in (`powershell -NoProfile -Command "foreach ($package in (Get-AppxPackage -Name '*CodexPrimaryRuntime*')) { $package.InstallLocation }"`) do if exist "%%P\dependencies\python\python.exe" set "TASK_PY=%%P\dependencies\python\python.exe"
if exist "%TASK_PY%" (
  "%TASK_PY%" launch.py
) else (
  python launch.py
)
pause
