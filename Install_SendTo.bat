@echo off
setlocal
title Scan-Optimizer: SendTo-Verknuepfung installieren

set "SCRIPT_DIR=%~dp0"
set "BAT_PATH=%SCRIPT_DIR%OptimizeScans_SendTo.bat"
set "SENDTO_DIR=%APPDATA%\Microsoft\Windows\SendTo"
set "LINK_PATH=%SENDTO_DIR%\Scan-Optimizer.lnk"

if not exist "%BAT_PATH%" (
    echo FEHLER: Batch-Datei nicht gefunden: %BAT_PATH%
    pause
    exit /b 1
)

if not exist "%SENDTO_DIR%" (
    echo FEHLER: SendTo-Ordner nicht gefunden: %SENDTO_DIR%
    pause
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ws = New-Object -ComObject WScript.Shell; $s = $ws.CreateShortcut('%LINK_PATH%'); $s.TargetPath = '%BAT_PATH%'; $s.WorkingDirectory = '%SCRIPT_DIR%'; $s.Description = 'Scan-Optimizer: Scans verkleinern und aufhellen'; $s.Save()"

if exist "%LINK_PATH%" (
    echo Verknuepfung erfolgreich erstellt:
    echo   %LINK_PATH%
    echo.
    echo Jetzt koennen Sie Bilder im Explorer markieren, Rechtsklick
    echo "Senden an" - "Scan-Optimizer" auswaehlen.
) else (
    echo FEHLER: Verknuepfung konnte nicht erstellt werden.
)

pause
exit /b 0
