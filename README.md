# Scan-Optimizer

A Windows desktop application that automatically optimizes scanned documents — reducing file size by 95–99% while preserving text quality and color accuracy.

<img width="1953" height="1387" alt="grafik" src="https://github.com/user-attachments/assets/76b57720-7bbc-4dae-b996-ec05d7009bbc" />

Available documentation:

- English: [README.en.md](README.en.md)
- Deutsch: [README.de.md](README.de.md)
- Francais: [README.fr.md](README.fr.md)
- Espanol: [README.es.md](README.es.md)
- 中文: [README.zh.md](README.zh.md)

## Features

- **Automatic codec selection** — chooses between 1-bit, 2-bit, 4-bit grayscale, and indexed-color PNG based on page content
- **Deskew** — corrects page rotation automatically
- **Halftone / dithered page detection** — applies a specialized pipeline (median smoothing at full resolution) instead of destructive background processing
- **Background normalization** — brightens and cleans scanned paper backgrounds
- **Bleed-through removal** — suppresses text showing through from the back of the page
- **K-means color clustering** — reduces palette to the minimum needed colors
- **Optional OCR PDF** — exports searchable PDFs via Tesseract (auto-installed on demand)
- **GUI with live preview** — side-by-side before/after comparison with zoom and pan
- **SendTo integration** — process files directly from Windows Explorer right-click menu
- **Standalone launch** — open without files and load them via the GUI buttons

## Compression Results (test set)

| Input | Output codec | Compression |
|---|---|---|
| Standard scanned page | `png8-clustered` | ~97–99% |
| Black & white page | `png2-gray4` | ~96–98% |
| Halftone / dithered page | `png4-gray16-halftone` | ~95–97% |

## Requirements

- Windows 10 / 11 (64-bit)
- No Python installation required for the compiled release

## Installation (compiled release)

1. Download `Scan-Optimizer_v1.1_Release.zip` from [Releases](../../releases)
2. Extract to a permanent folder (e.g. `C:\Program Files\Scan-Optimizer\`)
3. Run `Install_SendTo.bat` — creates a **Send To** menu entry and a **Desktop shortcut**

The release package also includes localized installation guides: `README.en.txt`, `README.de.txt`, `README.fr.txt`, `README.es.txt`, and `README.zh.txt`.

## Usage

**With files (via Send To):** Select images in Explorer → right-click → Send to → Scan-Optimizer

**Standalone:** Launch from the Desktop shortcut, then use the **Add Files** or **Add Folder** buttons

## Development Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install opencv-python-headless numpy pillow scikit-image reportlab
```

Run the GUI:
```powershell
python scan_settings_gui.py [image1.jpg image2.jpg ...]
```

Run the optimizer directly (no GUI):
```powershell
python optimize_scans.py --longest-side 2000 --format auto image.jpg
```

Build the release exe:
```powershell
.\.venv\Scripts\pyinstaller.exe --onedir --windowed --name "Scan-Optimizer" --add-data "settings.json;." scan_settings_gui.py
```

## License

MIT
