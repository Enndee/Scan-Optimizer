# Scan-Optimizer v1.1

## Highlights

- Faster batch processing through page-level parallelization on multi-core systems.
- Faster OCR PDF creation through parallel OCR page extraction with a tuned worker cap.
- Smaller combined PDFs by embedding optimized page images directly instead of re-encoding temporary assets whenever possible.
- Improved handling of halftone and dithered scans with smoother background reconstruction and cleaner output.
- Better desktop workflow: no success popup, completion sound preserved, optional automatic opening of the final result, and cleanup that keeps only the final pipeline output.

## What's Changed

### Performance

- Added process-pool batch processing for multi-file runs.
- Added parallel OCR page extraction before PDF text-layer assembly.
- Tuned OCR worker selection for high-core Windows machines.

### Output Quality

- Improved halftone-region reconstruction to replace visible dither patterns with smooth filled regions while preserving text structure.
- Kept the fast working-resolution halftone path that balances quality and throughput better than the earlier full-resolution branch.

### PDF Generation

- Reduced combined PDF size substantially by reusing optimized page payloads directly when building PDFs.
- Preserved the fallback asset-conversion path for formats that cannot be embedded directly.

### GUI and Workflow

- Removed the final success popup.
- Kept completion sound feedback.
- Added support for automatically opening the final PDF or output folder after processing.
- Ensured intermediate pipeline files are removed when a final PDF or OCR PDF is produced.

### Documentation

- Updated the release package naming to `Scan-Optimizer_v1.1_Release.zip`.
- Refreshed the main and localized README files to match the new release naming.

## Package

- Release artifact: `Scan-Optimizer_v1.1_Release.zip`

## Upgrade Notes

- Existing users can replace the previous application folder with the v1.1 package and rerun `Install_SendTo.bat` if they want shortcuts refreshed.
- Tesseract remains optional and is still required only for OCR PDF output.