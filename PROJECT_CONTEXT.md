# Project Context

This file is a handoff document for future assistants and contributors.
It summarizes the important project facts, architecture, decisions, workflows,
and pitfalls that are easy to lose if chat history is unavailable.

## Purpose

Scan-Optimizer is a Windows-focused document scan optimization tool.
It reduces file size aggressively, typically by 95% to 99%, while preserving
text quality and acceptable color fidelity.

The project supports:

- CLI-based scan optimization
- a Tkinter desktop GUI with preview
- a compiled Windows release package
- Windows `Send to` integration
- optional OCR PDF generation via Tesseract

## Repository Identity

- GitHub repo: `https://github.com/Enndee/Scan-Optimizer`
- Default branch: `main`
- Release line currently in use: `v1.0`
- Current release asset name: `Scan-Optimizer_v1.0_Release.zip`

Important branch note:

- The project history originally ended up on `master` by mistake.
- It was later force-aligned onto `main`.
- `main` is the authoritative branch.
- If `master` still exists remotely, it is legacy and can be deleted.

## Top-Level Files

- `optimize_scans.py`
  Main optimization pipeline, CLI entry point, codec selection, PDF generation.

- `scan_settings_gui.py`
  Tkinter GUI entry point.

- `scan_gui_i18n.py`
  Central translation table and helpers for GUI localization.

- `settings.json`
  Default GUI/runtime settings in the repository root.

- `Install_SendTo.bat`
  Development-time installer for Windows SendTo integration.

- `OptimizeScans_SendTo.bat`
  Development-time launcher for GUI startup through SendTo.

- `release/`
  Text/manual/package helper files for the compiled Windows release.

- `PROJECT_CONTEXT.md`
  This handoff file.

## Main Architecture

### 1. CLI / Processing Core

The processing core lives in `optimize_scans.py`.

Key responsibilities:

- load and normalize images
- detect page type
- deskew scans
- clean paper background
- preserve text and dark structure
- detect halftone / dithered pages
- choose a compact output codec automatically
- optionally combine results into PDF / OCR PDF

Key dataclasses:

- `PipelineParams`
- `CodecResult`
- `BenchmarkResult`
- `ColorPageAnalysis`

Relevant CLI arguments include:

- `--longest-side`
- `--format auto|png`
- `--white-threshold`
- `--output-suffix`
- `--combine-pdf`
- `--ocr-pdf`
- `--ocr-lang`

Important OCR mode note:

- the current product only exposes plain OCR PDF generation
- OCR PDF uses the optimized raster pages plus an invisible text layer for search
- notes from the removed text-to-vector experiment were preserved in `TEXT_VECTOR_INSIGHTS.md`

Supported input extensions:

- `.bmp`
- `.jpeg`
- `.jpg`
- `.png`
- `.tif`
- `.tiff`
- `.webp`

### 2. GUI

The GUI is implemented in `scan_settings_gui.py` as a Tkinter application.

Main class:

- `App(tk.Tk)`

High-level GUI features:

- start with or without input files
- add multiple files
- add a folder of images
- clear file list
- live preview with optimized output simulation
- zoom / original-image inspection
- optional PDF and OCR PDF generation
- optional automatic opening of the generated result PDF or output folder
- language dropdown in the bottom-left corner

### 3. GUI Localization

Localization is centralized in `scan_gui_i18n.py`.

Supported GUI languages:

- English (`en`)
- German (`de`)
- French (`fr`)
- Spanish (`es`)
- Chinese (`zh`)

`scan_gui_i18n.py` contains:

- `LANGUAGE_OPTIONS`
- `UI_STRINGS`
- `FORMAT_LABELS`
- `FORMAT_HINTS`
- `TOOLTIPS`
- helper functions such as `translate()`, `get_format_label()`, `get_format_key()`

Important implementation detail:

- GUI strings are not supposed to be hardcoded in widgets anymore.
- New user-facing GUI text should be added to `scan_gui_i18n.py` and referenced through translation helpers.

## Current Processing Strategy

### Standard pages

The optimizer analyzes page content and chooses a PNG strategy that trades off
size and fidelity better than naive fixed output.

Typical outputs:

- monochrome / grayscale documents: compact grayscale PNG presets
- color documents: indexed PNG with clustered palette

### Halftone / Dithered pages

This was a major area of iteration in the project and is important context.

Problem that was solved:

- Background-cleaning steps that work well for normal scans damaged dithered or halftone pages.
- Earlier attempts caused text degradation, Moire artifacts, or weak gray text loss.

Current chosen strategy:

- detect halftone pages early
- avoid destructive background processing for those pages
- process the full-resolution image first
- apply deskew at full resolution if needed
- convert to grayscale and smooth with `cv2.medianBlur(gray, 3)` at full resolution
- downscale only at the end
- encode halftone pages as 4-bit grayscale PNG at output resolution

This path was chosen because it produced the best balance of:

- text quality
- preservation of dithered backgrounds
- high compression

Observed result during testing:

- around 95.6% to 96.9% size reduction on halftone examples after the full-resolution median workflow

Important note:

- If halftone handling regresses, first inspect the halftone branch in `optimize_image()` and the halftone codec logic in the PNG selection functions.

## Important Historical Decisions

These are worth preserving because they were based on visual comparisons and multiple iterations.

### Halftone handling

Final direction:

- do not run the normal destructive cleanup path on dithered pages
- keep processing resolution high until the last step
- use 4-bit grayscale PNG for halftone output

Rejected / worse approaches from prior iterations:

- partial dot removal with text-protect zones that produced Moire
- fully preserving raw dither in 8-bit grayscale at output resolution because compression was too weak
- 4-bit grayscale at original full resolution because file size stayed too large
- applying the median filter after early downscaling because it visibly reduced text quality

### Release packaging

Important Windows-specific issue:

- `release/dist/Scan-Optimizer` can become locked by Windows or by a running executable.
- When PyInstaller cannot delete that folder, builds fail with `PermissionError`.

Working solution used in this project:

- build into `release_staging/dist` instead of overwriting `release/dist`
- copy release text/config files into `release_staging`
- zip `release_staging/*`

If packaging fails again, use staging instead of trying to force-delete a locked `release/dist` tree.

## Settings Files

### Root settings

`settings.json` in the repository root stores defaults such as:

- `longest_side`
- `format`
- `combine_pdf`
- `ocr_pdf`
- `open_result`
- `white_threshold`
- `output_suffix`
- `zoom_factor`
- `language`

### Release settings

`release/settings.json` mirrors the packaged defaults.

Important maintenance note:

- if new default GUI settings are added in the root settings file, keep `release/settings.json` in sync as well

### Frozen executable behavior

When compiled with PyInstaller:

- the GUI reads `settings.json` from the executable directory, not from the bundled internal path

This behavior is implemented intentionally so users can edit settings next to the compiled app.

## Tesseract / OCR

OCR is optional.

Current behavior:

- OCR PDF generation requires Tesseract
- the GUI can attempt a local Tesseract installation using `winget`
- local Tesseract is copied into `.venv/Tools/Tesseract-OCR`
- OCR language default is `deu+eng`

Current OCR PDF variants:

- plain OCR PDF:
  invisible OCR text layer over the optimized raster pages

Important implementation detail:

- the GUI worker must mirror the CLI routing logic for OCR PDFs

Historical note:

- a ClearScan / VectorScan branch was explored and later removed again
- the useful findings from that work were captured in `TEXT_VECTOR_INSIGHTS.md`

Important limitation:

- Tesseract installation automation is Windows-specific
- if `winget` is unavailable, the install helper fails by design and shows a translated error

## Release Package Layout

Release package contents are intended to include:

- `dist/Scan-Optimizer/Scan-Optimizer.exe`
- `Install_SendTo.bat`
- `OptimizeScans_SendTo.bat`
- `settings.json`
- localized manuals:
  - `README.txt`
  - `README.en.txt`
  - `README.de.txt`
  - `README.fr.txt`
  - `README.es.txt`
  - `README.zh.txt`

Release packaging is Windows-oriented.

The release installer currently creates:

- a Desktop shortcut
- a Windows `Send to` shortcut

## Documentation Files

Repository documentation currently exists in multiple languages:

- `README.md`
- `README.en.md`
- `README.de.md`
- `README.fr.md`
- `README.es.md`
- `README.zh.md`

Release-package manuals also exist in matching text-file form under `release/`.

## Development Environment

The project uses a local virtual environment in `.venv`.

Important Python packages used by the project:

- `opencv-python-headless`
- `numpy`
- `Pillow`
- `scikit-image`
- `reportlab`
- `PyInstaller` for release builds

Known environment warning:

- some runs showed a SciPy / NumPy compatibility warning related to `structural_similarity`
- specifically, SciPy expected a NumPy version `< 2.3.0` while the environment had `2.3.5`
- this warning did not block execution in the observed runs, but it should be cleaned up if environment maintenance is done later

## Common Commands

### Run GUI in development

```powershell
python scan_settings_gui.py
```

### Run CLI directly

```powershell
python optimize_scans.py --longest-side 2000 --format auto image.jpg
```

### Build release executable

```powershell
.\.venv\Scripts\pyinstaller.exe --onedir --windowed --name "Scan-Optimizer" --add-data "settings.json;." scan_settings_gui.py
```

### Preferred staged build if `release/dist` is locked

```powershell
.\.venv\Scripts\pyinstaller.exe --onedir --windowed --name "Scan-Optimizer" --add-data "settings.json;." --distpath ".\release_staging\dist" --workpath ".\build_staging" --specpath "." --noconfirm scan_settings_gui.py
```

Then:

- copy `settings.json` into `release_staging/dist/Scan-Optimizer/`
- copy release manuals and batch files into `release_staging/`
- zip `release_staging/*`

## Git and Tracking Rules

Important ignore rules already in place:

- `.venv/`
- `build/`
- `build_staging/`
- `release/dist/`
- `release_staging/`
- `Testbild/`
- `*.zip`

Important repository rule:

- local test images in `Testbild/` are not part of the repository and should stay excluded

## Known Current State

At the time this file was created, the project includes:

- multilingual GUI support
- localized documentation
- packaged Windows release with `Scan-Optimizer.exe`
- GitHub `main` branch aligned with the actual project history
- GitHub `v1.0` release asset replaced with the multilingual package

## Advice for Future Assistants

If you need to continue work on this project:

1. Start with `README.md`, then this file.
2. Inspect `scan_settings_gui.py`, `scan_gui_i18n.py`, and `optimize_scans.py` together.
3. Treat halftone handling as sensitive. Visual quality regressions are easy to introduce.
4. If packaging fails, assume a locked `release/dist` folder before assuming code breakage.
5. Keep root and release settings synchronized.
6. Add new GUI strings only through the i18n layer.
7. Keep `main` as the source of truth.

## Suggested Maintenance

This file should be updated when any of the following changes:

- release workflow
- branch/release conventions
- supported GUI languages
- default settings structure
- halftone processing strategy
- OCR installation workflow
- packaging layout
