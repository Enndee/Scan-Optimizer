@echo off
setlocal
title Scan-Optimizer

set "SCRIPT_DIR=%~dp0"
set "EXE_PATH=%SCRIPT_DIR%dist\Scan-Optimizer\Scan-Optimizer.exe"

if not exist "%EXE_PATH%" (
    echo ERROR: Program not found: "%EXE_PATH%"
    echo Make sure the release folder is complete.
    pause
    exit /b 1
)

if "%~1"=="" (
    start "" "%EXE_PATH%"
) else (
    start "" "%EXE_PATH%" %*
)
exit /b 0