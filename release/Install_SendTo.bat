@echo off
setlocal
title Scan-Optimizer: Install shortcuts

set "SCRIPT_DIR=%~dp0"
set "BAT_PATH=%SCRIPT_DIR%OptimizeScans_SendTo.bat"
set "EXE_PATH=%SCRIPT_DIR%dist\Scan-Optimizer\Scan-Optimizer.exe"
set "SENDTO_DIR=%APPDATA%\Microsoft\Windows\SendTo"
set "LINK_PATH=%SENDTO_DIR%\Scan-Optimizer.lnk"
set "DESKTOP_LINK=%USERPROFILE%\Desktop\Scan-Optimizer.lnk"

if not exist "%BAT_PATH%" (
    echo ERROR: Launcher not found: %BAT_PATH%
    pause
    exit /b 1
)

if not exist "%EXE_PATH%" (
    echo ERROR: Executable not found: "%EXE_PATH%"
    echo Make sure the dist folder is present and complete.
    pause
    exit /b 1
)

if not exist "%SENDTO_DIR%" (
    echo ERROR: SendTo folder not found: %SENDTO_DIR%
    pause
    exit /b 1
)

echo Creating Send To shortcut ...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ws = New-Object -ComObject WScript.Shell; $s = $ws.CreateShortcut('%LINK_PATH%'); $s.TargetPath = '%BAT_PATH%'; $s.WorkingDirectory = '%SCRIPT_DIR%'; $s.IconLocation = '%EXE_PATH%,0'; $s.Description = 'Scan-Optimizer: Reduce and enhance scanned documents'; $s.Save()"

if exist "%LINK_PATH%" (
    echo   OK: %LINK_PATH%
) else (
    echo ERROR: Could not create Send To shortcut.
)

echo.
echo Creating Desktop shortcut ...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ws = New-Object -ComObject WScript.Shell; $s = $ws.CreateShortcut('%DESKTOP_LINK%'); $s.TargetPath = '%EXE_PATH%'; $s.WorkingDirectory = '%SCRIPT_DIR%dist\Scan-Optimizer'; $s.IconLocation = '%EXE_PATH%,0'; $s.Description = 'Scan-Optimizer: Reduce and enhance scanned documents'; $s.Save()"

if exist "%DESKTOP_LINK%" (
    echo   OK: %DESKTOP_LINK%
) else (
    echo ERROR: Could not create Desktop shortcut.
)

echo.
echo Installation complete.
echo.
echo Usage:
echo   - Send To: Select images in Explorer, right-click - "Send to" - "Scan-Optimizer"
echo   - Desktop: Double-click "Scan-Optimizer" to launch without files
pause
exit /b 0
