======================================
 Scan-Optimizer -- Installation Guide
======================================

PACKAGE CONTENTS
-----------------
  dist\Scan-Optimizer\    Compiled application (Scan-Optimizer.exe + libraries)
  Install_SendTo.bat      Installer (creates Send To entry and Desktop shortcut)
  OptimizeScans_SendTo.bat  Launcher used by the "Send to" context menu entry
  settings.json           Default settings (auto-created on first run)
   README.txt              Default English guide
   README.en.txt           English guide
   README.de.txt           German guide
   README.fr.txt           French guide
   README.es.txt           Spanish guide
   README.zh.txt           Chinese guide


QUICK INSTALL (recommended)
-----------------------------
1. Copy (or extract) this folder to a permanent location, for example:
     C:\Program Files\Scan-Optimizer\
   or
     D:\Tools\Scan-Optimizer\

   IMPORTANT: Do NOT move the folder afterwards — the shortcuts point to
   the chosen path.

2. Double-click "Install_SendTo.bat" and confirm.
   The script creates:
     a) A "Send to" entry in the Windows Explorer context menu
     b) A Desktop shortcut called "Scan-Optimizer"

3. Done! The application can be started in two ways:


USAGE
------
A) With image files (via "Send to"):
   - Select one or more image files in Explorer (JPG, PNG, TIF, BMP, WEBP)
   - Right-click -> "Send to" -> "Scan-Optimizer"
   - The dialog opens with the selected files already loaded

B) Standalone (without pre-selecting files):
   - Double-click the Desktop shortcut "Scan-Optimizer"
     OR launch "dist\Scan-Optimizer\Scan-Optimizer.exe" directly
   - Load files inside the application using the buttons:
       "Add Files"   -- select individual image files
       "Add Folder"  -- load all images from a folder
       "Clear List"  -- reset the file list
   - Change the GUI language at the bottom-left corner via the language dropdown

C) Preview:
   - Click a file in the left list to select it
   - Click "Preview" to see the optimized result
   - Scroll wheel to zoom, drag to pan

D) Processing:
   - Adjust settings as needed (resolution, codec, brightness ...)
   - Click "Start"
   - Results are saved in the subfolder "optimized_scans\"


SETTINGS
---------
The file "dist\Scan-Optimizer\settings.json" stores the last used settings
and is loaded automatically on startup. You can open it in any text editor
to change default values.


MOVING / REINSTALLING
----------------------
To move the folder to a different location:
1. Move the folder
2. Run "Install_SendTo.bat" again -- shortcuts will be updated


SYSTEM REQUIREMENTS
--------------------
- Windows 10 / 11 (64-bit)
- No Python installation required
- No internet connection required (except for the optional Tesseract OCR feature)


TESSERACT OCR (optional)
-------------------------
To create searchable PDFs with text recognition (OCR), Tesseract is required.
The application provides a guided installer under Settings -> Install Tesseract OCR.


UNINSTALL
----------
1. Delete the Send To entry: %APPDATA%\Microsoft\Windows\SendTo\Scan-Optimizer.lnk
2. Delete the Desktop shortcut: Desktop\Scan-Optimizer.lnk
3. Delete the application folder


======================================
