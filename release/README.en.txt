======================================
 Scan-Optimizer -- Installation Guide
======================================

PACKAGE CONTENTS
-----------------
  dist\Scan-Optimizer\    Compiled application (Scan-Optimizer.exe + libraries)
  Install_SendTo.bat      Installer (creates Send To entry and Desktop shortcut)
  OptimizeScans_SendTo.bat  Launcher used by the "Send to" context menu entry
  settings.json           Default settings
  README.en.txt           This file


INSTALLATION
-------------
1. Extract this folder to a permanent location.
2. Run Install_SendTo.bat.
3. A Desktop shortcut and a Send To entry will be created.


USAGE
------
- Explorer: right-click image files -> Send to -> Scan-Optimizer
- Standalone: start Scan-Optimizer.exe and use Add Files / Add Folder
- Change GUI language from the dropdown in the bottom-left corner


UNINSTALL
----------
1. Delete %APPDATA%\Microsoft\Windows\SendTo\Scan-Optimizer.lnk
2. Delete Desktop\Scan-Optimizer.lnk
3. Delete the application folder


======================================