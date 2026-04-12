# Text to Vector Insights

This note preserves the useful engineering lessons from the removed text-to-vector OCR PDF experiment.
The feature itself was intentionally removed, but several findings remain relevant for future OCR, halftone cleanup, and compression work.

## What Worked Well

- OCR-guided word regions were a better unit of work than whole-page vectorization.
- Tracing from the original source page was visibly better than tracing from the already optimized output.
- Reconstructing halftone areas into smooth filled color regions before OCR or tracing improved both readability and robustness.
- A hidden OCR text layer remained the right way to preserve searchability independently of visible rendering experiments.

## Geometry and Rendering Lessons

- The traced path coordinate systems were easy to get wrong. Potrace-style image coordinates use y-down, while PDF placement uses y-up.
- Letter holes only rendered correctly when outer and inner contours were combined into one path and drawn with the even-odd fill rule.
- Small glyphs needed upsampling, blur, and a light morphological close before tracing to avoid jagged or broken outlines.
- Extra crop padding around each OCR word was necessary to avoid clipping ascenders and top edges.

## OCR Lessons

- Full-resolution OCR improved recall compared with OCR on the already downscaled output image.
- A two-pass OCR strategy was more robust than relying on a single Tesseract page segmentation mode.
- Lowering the visible replacement confidence threshold improved recall, but it also increased the amount of expensive downstream work.
- Numbers should not be treated as a special technical case in the OCR layer. Searchability should stay complete even if visible rendering strategies change.

## Color and Halftone Lessons

- Dark text color should be sampled from the darkest actual ink pixels, not from an average over the full box.
- Near-black text should be snapped to black when reconstruction otherwise washes it out.
- For dithered pages, average-color background reconstruction was more useful than preserving raw raster dots when the goal was compression.
- The most promising compression direction is to make the halftone-to-filled-background reconstruction more reliable while keeping text and structure protected.

## Performance Lessons

- The expensive part was not basic OCR PDF generation. It was the visible per-word tracing and overlay assembly.
- On Windows, pytesseract temp-file cleanup needed defensive handling to avoid transient file-lock failures.
- If a future experimental rendering path is added again, it should always report granular progress during the post-processing phase.

## Practical Direction Forward

For future work, the highest-value path is:

1. Improve dither and halftone detection.
2. Replace more dithered background with smooth filled color regions.
3. Preserve text and meaningful graphics aggressively.
4. Measure compression gains against the current plain OCR PDF path.
