@echo off
setlocal
for %%I in ("%~dp0.") do set "PROJECT_ROOT=%%~fI"
set "PORT_ARG="
set "FIRST_ARG=_%~1"
if /i "%FIRST_ARG:~0,4%"=="_COM" if "%~2"=="" set "PORT_ARG=%~1"
if defined PORT_ARG (
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\launch_bridge.ps1" -ProjectRoot "%PROJECT_ROOT%" -Port "%PORT_ARG%"
) else (
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\launch_bridge.ps1" -ProjectRoot "%PROJECT_ROOT%" %*
)
set "EXITCODE=%ERRORLEVEL%"
if not "%EXITCODE%"=="0" echo Bridge launcher exited with code %EXITCODE%.
echo(%*| findstr.exe /i /c:"-NoPrompt" >nul
if errorlevel 1 pause
endlocal
