# Scan-Optimizer

A Windows desktop application that automatically optimizes scanned documents and usually reduces file size by 95-99% while preserving text clarity and color quality.

## Features

- Automatic codec selection for black-and-white, grayscale, halftone, and color pages
- Deskew, background cleanup, and bleed-through reduction
- Special full-resolution halftone pipeline for dithered pages
- GUI with live preview, zoom, and before/after comparison
- Standalone launch plus Add Files / Add Folder buttons
- Optional searchable OCR PDF output via Tesseract
- Windows Send To integration

## Installation

1. Download `Scan-Optimizer_v1.0_Release.zip` from the GitHub Releases page.
2. Extract it to a permanent folder.
3. Run `Install_SendTo.bat` to create a Desktop shortcut and a Send To entry.

## Usage

- From Explorer: right-click one or more image files and choose `Send to -> Scan-Optimizer`
- Standalone: start `Scan-Optimizer.exe` or the Desktop shortcut, then use `Add Files` or `Add Folder`
- The GUI language can be changed from the dropdown in the bottom-left corner

## Supported GUI Languages

- English
- German
- French
- Spanish
- Chinese

## Development

Run the GUI:

```powershell
python scan_settings_gui.py
```

Build the release executable:

```powershell
.\.venv\Scripts\pyinstaller.exe --onedir --windowed --name "Scan-Optimizer" --add-data "settings.json;." scan_settings_gui.py
```