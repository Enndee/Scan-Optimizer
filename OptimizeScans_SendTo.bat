@echo off
setlocal enabledelayedexpansion
title Scan-Optimizer

set "SCRIPT_DIR=%~dp0"
set "PYTHON_EXE=%SCRIPT_DIR%.venv\Scripts\python.exe"
set "GUI_SCRIPT=%SCRIPT_DIR%scan_settings_gui.py"

if not exist "%GUI_SCRIPT%" (
    echo FEHLER: GUI-Script nicht gefunden: "%GUI_SCRIPT%"
    pause
    exit /b 1
)

if not exist "%PYTHON_EXE%" (
    where python >nul 2>&1
    if errorlevel 1 (
        echo FEHLER: Python nicht gefunden.
        echo Erwartet: %PYTHON_EXE%
        pause
        exit /b 1
    )
    set "PYTHON_EXE=python"
)

if "%~1"=="" (
    "%PYTHON_EXE%" "%GUI_SCRIPT%"
) else (
    "%PYTHON_EXE%" "%GUI_SCRIPT%" %*
)
exit /b %ERRORLEVEL%