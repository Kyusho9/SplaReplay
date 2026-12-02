@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "PYTHONUTF8=1"
set "APPDIR=%LOCALAPPDATA%\SplaReplay"
set "APPPY=%APPDIR%\venv\Scripts\python.exe"
if not exist "%APPPY%" (
    py -3.12-64 -m venv "%APPDIR%\venv"
    if errorlevel 1 goto failed
)
"%APPPY%" -c "from importlib.metadata import version; version('splatreplay')" >nul 2>&1
if errorlevel 1 (
    "%APPPY%" -m pip install "%~dp0splatreplay-0.1.0b2-py3-none-any.whl"
    if errorlevel 1 goto failed
)
"%APPPY%" -m splatreplay.cli --config "%APPDIR%\config\local.json" gui
if errorlevel 1 goto failed
exit /b 0
:failed
echo SplaReplay could not start. Install 64-bit Python 3.12 with the py launcher.
echo Keep the wheel beside this launcher. Check the message above and try again.
pause
exit /b 1
