from __future__ import annotations

import argparse
import multiprocessing
import os
import io
import itertools
import json
import shutil
import tempfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence
from uuid import uuid4

import cv2
import numpy as np
from PIL import Image
from skimage.metrics import structural_similarity


SUPPORTED_EXTENSIONS = {".bmp", ".jpeg", ".jpg", ".png", ".tif", ".tiff", ".webp"}
DEFAULT_OUTPUT_SUFFIX = "_optimized"
PNG_MONO_INDEX_COLORS = 4
PNG_COLOR_MODE_MIN_PAGE_RATIO = 0.012
PNG_COLOR_CLUSTER_TOLERANCE = 1
PNG_COLOR_CLUSTER_MIN_FRACTION = 0.05
PNG_COLOR_SIGNATURE_TRIGGER_AREA = 150
PNG_COLOR_MODE_MIN_CONTENT_RATIO = 0.035
PNG_COLOR_MIN_PALETTE_COLORS = 5
PNG_COLOR_MAX_PALETTE_COLORS = 32
PNG_COLOR_MIN_CHANNEL_SPREAD = 14
PNG_COLOR_MIN_SATURATION = 18
PNG_COLOR_HUE_BUCKET_SIZE = 6
PNG_COLOR_FLATTEN_SIGMA = 1.225
PNG_FIXED_CHROMATIC_PALETTE_CAP = 13
PNG_GRAY_LEVEL_COUNT = 2
PNG_COLOR_TEXT_FRINGE_MAX_AREA = 63
PNG_COLOR_TEXT_FRINGE_NEAR_RATIO = 0.4
PDF_MONO_MAX_CHROMATIC_RATIO = 0.03
PDF_JPEG_QUALITY = 75
PDF_COLOR_MIN_CONTENT_RATIO = 0.01
PDF_COLOR_MIN_COMPONENT_AREA = 48
PDF_COLOR_MIN_PIXEL_COUNT = 96
HALFTONE_DOT_MIN_GRAY = 228
HALFTONE_DOT_MAX_SATURATION = 20
HALFTONE_DOT_MAX_AREA = 4
HALFTONE_DOT_REMOVAL_MIN_GRAY = 150
HALFTONE_CHROMATIC_DOT_MAX_AREA = 12
HALFTONE_BLOCK_SIZE = 96
HALFTONE_TRIGGER_BLOCK_COUNT = 60
HALFTONE_TRIGGER_BLOCK_LEVEL = 80
HALFTONE_TRIGGER_MID_DARK_RATIO = 1.2
HALFTONE_REGION_SIGMA = 10.0
HALFTONE_REGION_DENSITY_THRESHOLD = 0.015
HALFTONE_REGION_MIN_COVERAGE = 0.05
HALFTONE_FILL_SIGMA = 80.0
HALFTONE_REGION_WIDEN_SIGMA_FACTOR = 0.3
HALFTONE_REGION_CLOSE_PX = 61
HALFTONE_CLOSE_SCALE_MAX = 3000
HALFTONE_SNAP_MIN_PX = 1000
DESKEW_ANALYSIS_MAX_SIDE = 1800
DESKEW_MAX_ANGLE = 4.0
DESKEW_COARSE_STEP = 0.5
DESKEW_FINE_STEP = 0.05
DESKEW_MIN_CORRECTION = 0.12
DESKEW_TEXT_GRAY_MAX = 205
DESKEW_TEXT_SATURATION_MAX = 96
DESKEW_MIN_TEXT_PIXELS = 600
DESKEW_HORIZONTAL_CLOSE = 21
DESKEW_COMPONENT_MIN_AREA = 80
DESKEW_COMPONENT_MIN_WIDTH = 36
DESKEW_COMPONENT_MIN_ASPECT = 3.0
DESKEW_LINE_CLOSE = 25
DESKEW_LINE_MIN_LENGTH = 80
DESKEW_LINE_MAX_GAP = 20
DESKEW_LINE_THRESHOLD = 30
DESKEW_MIN_VALID_LINES = 4
DESKEW_HINT_WINDOW = 0.6
DESKEW_HINT_STEP = 0.05
DESKEW_MIN_SCORE_GAIN = 1.0002
DESKEW_HINT_ACCEPT_FLOOR = 0.998
DESKEW_HINT_MIN_CORRECTION = 0.18
OCR_MAX_WORKERS = 16


@dataclass(frozen=True)
class PipelineParams:
    dark_threshold: int = 200
    color_saturation_threshold: int = 28
    blackhat_threshold: int = 12
    stroke_kernel: int = 9
    preserve_dilate: int = 2
    target_paper_value: int = 251
    max_brightening: float = 1.18
    background_sigma_divisor: float = 30.0
    crease_darkness: int = 11
    crease_min_gray: int = 190
    crease_max_saturation: int = 28
    horizontal_kernel_divisor: int = 34
    white_threshold: int = 230
    white_halo_dilate: int = 2
    white_max_saturation: int = 20
    bleedthrough_strong_gray: int = 180
    blacken_gray_max: int = 125


@dataclass(frozen=True)
class CodecResult:
    name: str
    extension: str
    payload: bytes
    size_bytes: int
    full_ssim: float
    preserve_ssim: float
    preserve_p99_error: float


@dataclass(frozen=True)
class BenchmarkResult:
    longest_side: int
    params: PipelineParams
    preserve_ssim: float
    preserve_mae: float
    background_mean: float
    white_fraction: float
    row_deviation_p95: float
    score: float


@dataclass(frozen=True)
class ColorPageAnalysis:
    white_mask: np.ndarray
    black_mask: np.ndarray
    gray_mask: np.ndarray
    chromatic_mask: np.ndarray
    flattened_image: np.ndarray | None
    chromatic_palette: list[list[int]]
    chromatic_page_ratio: float
    chromatic_content_ratio: float
    chromatic_candidates: int
    largest_component_area: int
    black_present: bool
    gray_present: bool


ProgressCallback = Callable[[float, str], None]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Optimize scanned documents by whitening paper, reducing fold marks and choosing a compact output codec."
    )
    parser.add_argument("inputs", nargs="*", help="Image files or folders to process.")
    parser.add_argument(
        "--longest-side",
        type=int,
        default=3000,
        help="Resize the longest side to this value. Use 0 to keep the original size. Default: 3000",
    )
    parser.add_argument(
        "--format",
        choices=["auto", "png"],
        default="auto",
        help=(
            "Output format. 'auto' (default) uses fixed PNG presets: black/white pages as 2-bit grayscale PNG, "
            "colour pages as dynamically indexed PNG. 'png' saves lossless 24-bit PNG."
        ),
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="Optional target directory. By default, each source folder gets an 'optimized_scans' subfolder.",
    )
    parser.add_argument(
        "--recursive",
        action="store_true",
        help="When an input is a directory, scan for images recursively.",
    )
    parser.add_argument(
        "--benchmark",
        action="store_true",
        help="Run parameter and resolution benchmarks against the input image(s) and print the best configuration.",
    )
    parser.add_argument(
        "--benchmark-json",
        type=Path,
        help="Optional path for benchmark details as JSON.",
    )
    parser.add_argument(
        "--max-size",
        type=int,
        default=0,
        metavar="KB",
        help=(
            "Deprecated. The PNG auto mode now uses fixed presets instead of a per-file budget search."
        ),
    )
    parser.add_argument(
        "--white-threshold",
        type=int,
        default=230,
        help="Gray threshold used to force bright background pixels to pure white. Default: 230",
    )
    parser.add_argument(
        "--output-suffix",
        default=DEFAULT_OUTPUT_SUFFIX,
        help=f"Suffix appended to optimized file names. Default: {DEFAULT_OUTPUT_SUFFIX}",
    )
    parser.add_argument(
        "--combine-pdf",
        action="store_true",
        help="After optimizing all input pages, combine them into a single PDF in the output folder.",
    )
    parser.add_argument(
        "--ocr-pdf",
        action="store_true",
        help="Create an additional searchable OCR PDF. Requires Tesseract OCR to be installed and available on PATH.",
    )
    parser.add_argument(
        "--ocr-lang",
        default="deu+eng",
        help="Tesseract OCR languages for --ocr-pdf. Default: deu+eng",
    )
    return parser.parse_args()


def odd(value: int) -> int:
    return value if value % 2 == 1 else value + 1


def clamp_uint8(image: np.ndarray) -> np.ndarray:
    return np.clip(image, 0, 255).astype(np.uint8)


def emit_progress(progress_callback: ProgressCallback | None, fraction: float, message: str) -> None:
    if progress_callback is None:
        return
    progress_callback(float(np.clip(fraction, 0.0, 1.0)), message)


def parallel_worker_count(task_count: int) -> int:
    if task_count <= 1:
        return 1
    cpu_total = os.cpu_count() or 1
    return max(1, min(task_count, max(1, cpu_total - 1)))


def load_image(path: Path) -> np.ndarray:
    image = Image.open(path).convert("RGB")
    return np.array(image, dtype=np.uint8)


def save_image_bytes(image_rgb: np.ndarray, image_format: str, **save_kwargs: object) -> bytes:
    buffer = io.BytesIO()
    Image.fromarray(image_rgb).save(buffer, format=image_format, **save_kwargs)
    return buffer.getvalue()


def save_indexed_png_bytes(image_rgb: np.ndarray, colors: int = 256) -> bytes:
    """Indexed PNG with white/black separation and MEDIANCUT content palette.

    Slot 0 = exact (255,255,255) white.
    Slot 1 = exact (0,0,0) black (if any pure-black pixels exist).
    Remaining slots are filled by MEDIANCUT on non-white, non-black content pixels.
    """
    white_mask = np.all(image_rgb == 255, axis=2)
    black_mask = np.all(image_rgb == 0, axis=2)
    content_mask = ~white_mask & ~black_mask
    content_px = image_rgb[content_mask]

    has_black = bool(np.any(black_mask))
    reserved = 2 if has_black else 1  # slot 0 = white, (slot 1 = black)

    if content_px.size == 0:
        # Only white and/or black pixels
        pal = [255, 255, 255, 0, 0, 0] + [0] * (768 - 6)
        out_idx = np.zeros(image_rgb.shape[:2], dtype=np.uint8)
        if has_black:
            out_idx[black_mask] = 1
        out_img = Image.fromarray(out_idx, mode="P")
        out_img.putpalette(pal)
        buf = io.BytesIO()
        out_img.save(buf, format="PNG", optimize=True)
        return buf.getvalue()

    content_slots = max(1, min(colors - reserved, 256 - reserved))

    # Learn MEDIANCUT palette from a sample of content pixels (excluding white & black).
    MAX_SAMPLE = 131072
    if len(content_px) > MAX_SAMPLE:
        step = max(1, len(content_px) // MAX_SAMPLE)
        sample = content_px[::step][:MAX_SAMPLE]
    else:
        sample = content_px
    q_content = Image.fromarray(sample.reshape(1, -1, 3)).quantize(
        colors=content_slots, method=0, dither=0
    )
    raw_pal = q_content.getpalette()
    content_pal_flat = raw_pal[:content_slots * 3]
    content_pal = np.array(content_pal_flat, dtype=np.int32).reshape(-1, 3)

    # Nearest-neighbour: map ALL content pixels to closest palette entry.
    content_int = content_px.astype(np.int32)
    CHUNK = 8192
    nn_idx = np.empty(len(content_int), dtype=np.uint8)
    for i in range(0, len(content_int), CHUNK):
        chunk = content_int[i:i + CHUNK]
        diff = chunk[:, None, :] - content_pal[None, :, :]
        nn_idx[i:i + CHUNK] = (
            np.argmin((diff * diff).sum(axis=2), axis=1) + reserved
        ).astype(np.uint8)

    out_idx = np.zeros(image_rgb.shape[:2], dtype=np.uint8)  # 0 = white
    if has_black:
        out_idx[black_mask] = 1
    out_idx[content_mask] = nn_idx

    pal_bytes: list[int] = [255, 255, 255]  # slot 0 = exact white
    if has_black:
        pal_bytes += [0, 0, 0]              # slot 1 = exact black
    pal_bytes += content_pal_flat
    pal_bytes += [0] * (768 - len(pal_bytes))

    out_img = Image.fromarray(out_idx, mode="P")
    out_img.putpalette(pal_bytes)
    buf = io.BytesIO()
    out_img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def save_monochrome_png_bytes(image_rgb: np.ndarray, colors: int = PNG_MONO_INDEX_COLORS) -> bytes:
    gray = rgb_to_gray(image_rgb)

    levels = np.linspace(0, 255, max(2, min(colors, 256)), dtype=np.uint8)
    indices = np.rint(gray.astype(np.float32) * (len(levels) - 1) / 255.0).astype(np.uint8)

    palette: list[int] = []
    for value in levels:
        palette.extend([int(value), int(value), int(value)])
    palette.extend([0] * (768 - len(palette)))

    buf = io.BytesIO()
    out_img = Image.fromarray(indices, mode="P")
    out_img.putpalette(palette)
    out_img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def build_gray_palette(gray_values: np.ndarray, level_count: int = PNG_GRAY_LEVEL_COUNT) -> list[list[int]]:
    if gray_values.size == 0 or level_count <= 0:
        return []

    quantiles = np.linspace(0.35, 0.8, level_count)
    palette: list[list[int]] = []
    last_value: int | None = None
    for quantile in quantiles:
        value = int(np.clip(np.quantile(gray_values, quantile), 24, 232))
        if last_value is None or abs(value - last_value) >= 12:
            palette.append([value, value, value])
            last_value = value
    return palette


def get_content_masks(
    image_rgb: np.ndarray,
    preserve_mask: np.ndarray,
    params: PipelineParams,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    gray = rgb_to_gray(image_rgb)
    hsv = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2HSV)
    saturation = hsv[:, :, 1]
    value = hsv[:, :, 2]
    channel_spread = np.ptp(image_rgb.astype(np.int16), axis=2)

    white_mask = np.all(image_rgb >= 250, axis=2)
    black_mask = preserve_mask & (gray <= params.blacken_gray_max) & (saturation < 40)
    chromatic_mask = (
        preserve_mask
        & (~white_mask)
        & (~black_mask)
        & (value < 250)
        & (channel_spread >= PNG_COLOR_MIN_CHANNEL_SPREAD)
        & ((saturation >= PNG_COLOR_MIN_SATURATION) | (channel_spread >= PNG_COLOR_MIN_CHANNEL_SPREAD))
    )
    chromatic_mask = remove_text_fringe_colors(chromatic_mask, black_mask)
    gray_mask = preserve_mask & (~white_mask) & (~black_mask) & (~chromatic_mask)
    return white_mask, black_mask, gray_mask, chromatic_mask


def remove_text_fringe_colors(chromatic_mask: np.ndarray, black_mask: np.ndarray) -> np.ndarray:
    if not np.any(chromatic_mask):
        return chromatic_mask

    text_support = cv2.dilate(
        black_mask.astype(np.uint8),
        cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)),
    ).astype(bool)
    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(chromatic_mask.astype(np.uint8), connectivity=8)
    areas = stats[:, cv2.CC_STAT_AREA].astype(np.int32)
    touching = np.bincount(labels[text_support & chromatic_mask].ravel(), minlength=num_labels).astype(np.int32)
    near_ratio = touching.astype(np.float32) / np.maximum(areas, 1)
    keep_labels = np.ones(num_labels, dtype=bool)
    keep_labels[0] = False
    drop_labels = (areas <= PNG_COLOR_TEXT_FRINGE_MAX_AREA) & (near_ratio >= PNG_COLOR_TEXT_FRINGE_NEAR_RATIO)
    keep_labels[drop_labels] = False
    return keep_labels[np.asarray(labels, dtype=np.intp)]


def analyze_color_page(
    image_rgb: np.ndarray,
    preserve_mask: np.ndarray,
    params: PipelineParams,
) -> ColorPageAnalysis:
    white_mask, black_mask, gray_mask, chromatic_mask = get_content_masks(image_rgb, preserve_mask, params)
    chromatic_page_ratio = float(chromatic_mask.mean())
    black_present = bool(np.any(black_mask))
    gray_present = bool(np.any(gray_mask))

    if not np.any(chromatic_mask):
        return ColorPageAnalysis(
            white_mask=white_mask,
            black_mask=black_mask,
            gray_mask=gray_mask,
            chromatic_mask=chromatic_mask,
            flattened_image=None,
            chromatic_palette=[],
            chromatic_page_ratio=chromatic_page_ratio,
            chromatic_content_ratio=0.0,
            chromatic_candidates=0,
            largest_component_area=0,
            black_present=black_present,
            gray_present=gray_present,
        )

    num_labels, _, stats, _ = cv2.connectedComponentsWithStats(chromatic_mask.astype(np.uint8), connectivity=8)
    largest_component_area = int(stats[1:, cv2.CC_STAT_AREA].max()) if num_labels > 1 else 0
    flattened_image = flatten_chromatic_regions(image_rgb, chromatic_mask)
    chromatic_palette = build_chromatic_palette(flattened_image, chromatic_mask)
    content_mask = black_mask | gray_mask | chromatic_mask
    content_pixels = int(content_mask.sum())
    chromatic_content_ratio = float(chromatic_mask.sum() / content_pixels) if content_pixels else 0.0
    return ColorPageAnalysis(
        white_mask=white_mask,
        black_mask=black_mask,
        gray_mask=gray_mask,
        chromatic_mask=chromatic_mask,
        flattened_image=flattened_image,
        chromatic_palette=chromatic_palette,
        chromatic_page_ratio=chromatic_page_ratio,
        chromatic_content_ratio=chromatic_content_ratio,
        chromatic_candidates=len(chromatic_palette),
        largest_component_area=largest_component_area,
        black_present=black_present,
        gray_present=gray_present,
    )


def flatten_chromatic_regions(
    image_rgb: np.ndarray,
    chromatic_mask: np.ndarray,
) -> np.ndarray:
    if not np.any(chromatic_mask):
        return image_rgb

    hsv = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2HSV)
    hue_buckets = (hsv[:, :, 0] // PNG_COLOR_HUE_BUCKET_SIZE).astype(np.int32)
    result = image_rgb.astype(np.float32).copy()

    for bucket in np.unique(hue_buckets[chromatic_mask]):
        bucket_mask = chromatic_mask & (hue_buckets == bucket)
        if int(bucket_mask.sum()) < 24:
            continue

        weight = bucket_mask.astype(np.float32)
        normalization = cv2.GaussianBlur(weight, (0, 0), sigmaX=PNG_COLOR_FLATTEN_SIGMA, sigmaY=PNG_COLOR_FLATTEN_SIGMA)
        normalization = np.maximum(normalization, 1e-5)
        for channel in range(3):
            weighted_channel = image_rgb[:, :, channel].astype(np.float32) * weight
            averaged = cv2.GaussianBlur(
                weighted_channel,
                (0, 0),
                sigmaX=PNG_COLOR_FLATTEN_SIGMA,
                sigmaY=PNG_COLOR_FLATTEN_SIGMA,
            ) / normalization
            result[:, :, channel][bucket_mask] = averaged[bucket_mask]

    return np.clip(np.rint(result), 0, 255).astype(np.uint8)


def build_chromatic_palette(
    image_rgb: np.ndarray,
    chromatic_mask: np.ndarray,
) -> list[list[int]]:
    if not np.any(chromatic_mask):
        return []

    hsv = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2HSV)
    pixels_rgb = image_rgb[chromatic_mask].astype(np.float32)
    pixels_hsv = hsv[chromatic_mask].astype(np.int32)
    hue_buckets = (pixels_hsv[:, 0] // PNG_COLOR_HUE_BUCKET_SIZE).astype(np.int32)

    def choose_representative(group_rgb: np.ndarray, group_hsv: np.ndarray) -> list[int]:
        spread = group_rgb.max(axis=1) - group_rgb.min(axis=1)
        score = group_hsv[:, 1].astype(np.int32) * 4 + spread.astype(np.int32) * 2
        best_idx = int(np.argmax(score))
        representative = group_rgb[best_idx]
        return np.clip(np.rint(representative), 0, 255).astype(np.uint8).tolist()

    total = len(pixels_rgb)
    min_count = max(12, int(total * 0.005))
    bucket_entries: list[list[tuple[int, int, list[int]]]] = []
    for bucket in np.unique(hue_buckets):
        bucket_mask = hue_buckets == bucket
        count = int(bucket_mask.sum())
        if count < min_count:
            continue

        bucket_rgb = pixels_rgb[bucket_mask]
        bucket_hsv = pixels_hsv[bucket_mask]
        values = bucket_hsv[:, 2]
        value_span = int(np.percentile(values, 90) - np.percentile(values, 10))

        subgroups: list[np.ndarray] = [np.ones(count, dtype=bool)]
        if count >= min_count * 2 and value_span >= 36:
            cutoff = int(np.median(values))
            dark_mask = values <= cutoff
            light_mask = values > cutoff
            if int(dark_mask.sum()) >= min_count // 2 and int(light_mask.sum()) >= min_count // 2:
                subgroups = [dark_mask, light_mask]

        entries: list[tuple[int, int, list[int]]] = []
        for subgroup in subgroups:
            subgroup_count = int(subgroup.sum())
            if subgroup_count < max(8, min_count // 2):
                continue
            subgroup_rgb = bucket_rgb[subgroup]
            subgroup_hsv = bucket_hsv[subgroup]
            representative = choose_representative(subgroup_rgb, subgroup_hsv)
            representative_value = max(representative)
            if representative_value < 48:
                continue
            representative_hsv = cv2.cvtColor(
                np.array([[representative]], dtype=np.uint8), cv2.COLOR_RGB2HSV
            )[0, 0]
            strength = int(max(np.mean(subgroup_hsv[:, 1]), int(representative_hsv[1])))
            entries.append((subgroup_count, strength, representative))

        if entries:
            entries.sort(key=lambda item: (item[1], item[0]), reverse=True)
            bucket_entries.append(entries)

    bucket_entries.sort(key=lambda entries: (entries[0][1], entries[0][0]), reverse=True)
    ordered: list[list[int]] = []
    depth = 0
    while len(ordered) < PNG_COLOR_MAX_PALETTE_COLORS:
        added = False
        for entries in bucket_entries:
            if depth < len(entries):
                ordered.append(entries[depth][2])
                added = True
                if len(ordered) >= PNG_COLOR_MAX_PALETTE_COLORS:
                    break
        if not added:
            break
        depth += 1

    return ordered


def save_clustered_color_png_bytes(
    image_rgb: np.ndarray,
    preserve_mask: np.ndarray,
    params: PipelineParams,
    palette_size: int,
    analysis: ColorPageAnalysis | None = None,
) -> bytes:
    analysis = analysis or analyze_color_page(image_rgb, preserve_mask, params)
    black_mask = analysis.black_mask
    gray_mask = analysis.gray_mask
    chromatic_mask = analysis.chromatic_mask
    flattened_image = analysis.flattened_image if analysis.flattened_image is not None else image_rgb
    mapping_image = image_rgb.copy()
    mapping_image[chromatic_mask] = flattened_image[chromatic_mask]

    neutral_palette: list[list[int]] = [[255, 255, 255]]
    if np.any(black_mask):
        neutral_palette.append([0, 0, 0])

    gray_values = rgb_to_gray(image_rgb)[gray_mask]
    neutral_palette.extend(build_gray_palette(gray_values))
    chromatic_palette = analysis.chromatic_palette
    palette = [*neutral_palette, *chromatic_palette]

    deduped: list[list[int]] = []
    seen: set[tuple[int, int, int]] = set()
    for color in palette:
        key = (int(color[0]), int(color[1]), int(color[2]))
        if key not in seen:
            seen.add(key)
            deduped.append([int(channel) for channel in color])

    palette_array = np.array(deduped[:palette_size], dtype=np.int32)
    neutral_colors = min(len(neutral_palette), len(palette_array))
    neutral_palette_array = palette_array[:neutral_colors]
    all_pixels = mapping_image.reshape(-1, 3).astype(np.int32)
    flat_chromatic_mask = chromatic_mask.reshape(-1)
    indices = np.empty(len(all_pixels), dtype=np.uint8)
    chunk = 8192
    for start in range(0, len(all_pixels), chunk):
        batch = all_pixels[start:start + chunk]
        batch_mask = flat_chromatic_mask[start:start + len(batch)]
        batch_indices = np.empty(len(batch), dtype=np.uint8)

        if np.any(batch_mask):
            color_batch = batch[batch_mask]
            color_diff = color_batch[:, None, :] - palette_array[None, :, :]
            batch_indices[batch_mask] = np.argmin(
                (color_diff * color_diff).sum(axis=2), axis=1
            ).astype(np.uint8)

        if np.any(~batch_mask):
            neutral_batch = batch[~batch_mask]
            neutral_diff = neutral_batch[:, None, :] - neutral_palette_array[None, :, :]
            batch_indices[~batch_mask] = np.argmin(
                (neutral_diff * neutral_diff).sum(axis=2), axis=1
            ).astype(np.uint8)

        indices[start:start + len(batch)] = batch_indices

    out_idx = indices.reshape(image_rgb.shape[:2])
    pal_bytes: list[int] = []
    for color in palette_array.tolist():
        pal_bytes.extend(color)
    pal_bytes.extend([0] * (768 - len(pal_bytes)))

    out_img = Image.fromarray(out_idx, mode="P")
    out_img.putpalette(pal_bytes)
    buf = io.BytesIO()
    out_img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def estimate_index_palette_size(
    image_rgb: np.ndarray,
    preserve_mask: np.ndarray,
    params: PipelineParams,
    analysis: ColorPageAnalysis | None = None,
) -> tuple[bool, int, dict[str, float]]:
    analysis = analysis or analyze_color_page(image_rgb, preserve_mask, params)
    chromatic_candidates = analysis.chromatic_candidates
    chromatic_clusters = min(chromatic_candidates, PNG_FIXED_CHROMATIC_PALETTE_CAP)

    color_mode = (
        analysis.chromatic_page_ratio >= PNG_COLOR_MODE_MIN_PAGE_RATIO
        or analysis.chromatic_content_ratio >= PNG_COLOR_MODE_MIN_CONTENT_RATIO
        or analysis.largest_component_area >= PNG_COLOR_SIGNATURE_TRIGGER_AREA
    )
    if color_mode:
        palette_size = 1 + int(analysis.black_present) + (PNG_GRAY_LEVEL_COUNT if analysis.gray_present else 0) + chromatic_clusters
        palette_size = max(PNG_COLOR_MIN_PALETTE_COLORS, palette_size)
        palette_size = min(PNG_COLOR_MAX_PALETTE_COLORS, palette_size)
    else:
        palette_size = PNG_MONO_INDEX_COLORS

    details = {
        "chromatic_page_ratio": analysis.chromatic_page_ratio,
        "chromatic_content_ratio": analysis.chromatic_content_ratio,
        "chromatic_clusters": float(chromatic_clusters),
        "chromatic_candidates": float(chromatic_candidates),
        "largest_component_area": float(analysis.largest_component_area),
        "black_present": float(int(analysis.black_present)),
        "gray_present": float(int(analysis.gray_present)),
        "palette_size": float(palette_size),
    }
    return color_mode, palette_size, details


def decode_image_bytes(payload: bytes) -> np.ndarray:
    return np.array(Image.open(io.BytesIO(payload)).convert("RGB"), dtype=np.uint8)


def resize_longest_side(image_rgb: np.ndarray, longest_side: int) -> np.ndarray:
    if longest_side <= 0:
        return image_rgb
    height, width = image_rgb.shape[:2]
    current_longest = max(height, width)
    if current_longest <= longest_side:
        return image_rgb
    scale = longest_side / float(current_longest)
    new_size = (max(1, int(round(width * scale))), max(1, int(round(height * scale))))
    return cv2.resize(image_rgb, new_size, interpolation=cv2.INTER_LANCZOS4)


def _is_in_output_folder(path: Path) -> bool:
    return any(part == "optimized_scans" for part in path.parts)


def list_input_images(paths: Sequence[str], recursive: bool) -> list[Path]:
    discovered: list[Path] = []
    for raw_path in paths:
        path = Path(raw_path)
        if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS:
            if not _is_in_output_folder(path.resolve()):
                discovered.append(path)
            continue
        if path.is_dir():
            iterator: Iterable[Path] = path.rglob("*") if recursive else path.glob("*")
            discovered.extend(
                candidate
                for candidate in iterator
                if candidate.suffix.lower() in SUPPORTED_EXTENSIONS
                and not _is_in_output_folder(candidate.resolve())
            )
    unique_sorted = sorted({item.resolve() for item in discovered})
    return unique_sorted


def rgb_to_gray(image_rgb: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(image_rgb, cv2.COLOR_RGB2GRAY)


def compute_content_cores(
    image_rgb: np.ndarray,
    params: PipelineParams,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    gray = rgb_to_gray(image_rgb)
    hsv = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2HSV)
    saturation = hsv[:, :, 1]
    value = hsv[:, :, 2]
    stroke_kernel = odd(max(3, params.stroke_kernel))
    blackhat_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (stroke_kernel, stroke_kernel))
    blackhat = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, blackhat_kernel)
    chromatic_core = (saturation > params.color_saturation_threshold) & (value < 250)
    neutral_core = ((gray < params.dark_threshold) | (blackhat > params.blackhat_threshold)) & (saturation < 40)
    return gray, saturation, value, blackhat, chromatic_core, neutral_core


def rotate_image(image: np.ndarray, angle_degrees: float, interpolation: int, border_value: int | tuple[int, int, int]) -> np.ndarray:
    height, width = image.shape[:2]
    center = ((width - 1) / 2.0, (height - 1) / 2.0)
    matrix = cv2.getRotationMatrix2D(center, angle_degrees, 1.0)
    return cv2.warpAffine(
        image,
        matrix,
        (width, height),
        flags=interpolation,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=border_value,
    )


def projection_alignment_score(mask: np.ndarray) -> float:
    row_sums = mask.sum(axis=1).astype(np.float32)
    total = float(row_sums.sum())
    if total <= 0.0:
        return 0.0
    return float(np.dot(row_sums, row_sums) / (total * total))


def _normalize_deskew_component_angle(angle: float, width: float, height: float) -> float:
    normalized = float(angle)
    if width < height:
        normalized += 90.0
    while normalized <= -45.0:
        normalized += 90.0
    while normalized > 45.0:
        normalized -= 90.0
    return normalized


def _deskew_candidate_is_better(
    angle: float,
    score: float,
    best_angle: float,
    best_score: float,
    preferred_angle: float | None,
) -> bool:
    if score > best_score + 1e-6:
        return True
    if abs(score - best_score) > 1e-6:
        return False
    if preferred_angle is not None:
        preferred_distance = abs(angle - preferred_angle)
        best_distance = abs(best_angle - preferred_angle)
        if preferred_distance + 1e-6 < best_distance:
            return True
        if abs(preferred_distance - best_distance) > 1e-6:
            return False
    return abs(angle) < abs(best_angle)


def estimate_component_deskew_hint(text_mask: np.ndarray) -> float | None:
    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(text_mask, connectivity=8)
    if num_labels <= 1:
        return None

    angle_weights: list[tuple[float, float]] = []
    for label in range(1, num_labels):
        area = int(stats[label, cv2.CC_STAT_AREA])
        width = int(stats[label, cv2.CC_STAT_WIDTH])
        height = int(stats[label, cv2.CC_STAT_HEIGHT])
        if area < DESKEW_COMPONENT_MIN_AREA or width < DESKEW_COMPONENT_MIN_WIDTH or height <= 0:
            continue

        aspect = width / max(float(height), 1.0)
        if aspect < DESKEW_COMPONENT_MIN_ASPECT:
            continue

        ys, xs = np.where(labels == label)
        if xs.size < 5:
            continue

        points = np.column_stack((xs.astype(np.float32), ys.astype(np.float32)))
        (_center, (rect_width, rect_height), rect_angle) = cv2.minAreaRect(points)
        component_angle = _normalize_deskew_component_angle(rect_angle, rect_width, rect_height)
        if abs(component_angle) > DESKEW_MAX_ANGLE:
            continue

        weight = area * max(aspect, 1.0)
        angle_weights.append((component_angle, weight))

    if not angle_weights:
        return None

    angles = np.array([item[0] for item in angle_weights], dtype=np.float32)
    weights = np.array([item[1] for item in angle_weights], dtype=np.float32)
    total_weight = float(weights.sum())
    if total_weight <= 0.0:
        return None
    return float(np.dot(angles, weights) / total_weight)


def estimate_line_deskew_hint(text_mask: np.ndarray) -> float | None:
    line_mask = cv2.morphologyEx(
        text_mask,
        cv2.MORPH_CLOSE,
        cv2.getStructuringElement(cv2.MORPH_RECT, (DESKEW_LINE_CLOSE, 1)),
    )
    lines = cv2.HoughLinesP(
        (line_mask * 255).astype(np.uint8),
        1,
        np.pi / 1800.0,
        threshold=DESKEW_LINE_THRESHOLD,
        minLineLength=DESKEW_LINE_MIN_LENGTH,
        maxLineGap=DESKEW_LINE_MAX_GAP,
    )
    if lines is None:
        return None

    angle_weights: list[tuple[float, float]] = []
    for x1, y1, x2, y2 in lines[:, 0, :]:
        dx = float(x2 - x1)
        dy = float(y2 - y1)
        if dx == 0.0:
            continue
        angle = float(np.degrees(np.arctan2(dy, dx)))
        if abs(angle) > DESKEW_MAX_ANGLE:
            continue
        length = float(np.hypot(dx, dy))
        if length < DESKEW_LINE_MIN_LENGTH:
            continue
        angle_weights.append((angle, length))

    if len(angle_weights) < DESKEW_MIN_VALID_LINES:
        return None

    angles = np.array([item[0] for item in angle_weights], dtype=np.float32)
    weights = np.array([item[1] for item in angle_weights], dtype=np.float32)
    total_weight = float(weights.sum())
    if total_weight <= 0.0:
        return None
    return float(np.dot(angles, weights) / total_weight)


def estimate_text_deskew_angle(image_rgb: np.ndarray, params: PipelineParams) -> float:
    analysis_image = resize_longest_side(image_rgb, DESKEW_ANALYSIS_MAX_SIDE)
    gray = rgb_to_gray(analysis_image)
    hsv = cv2.cvtColor(analysis_image, cv2.COLOR_RGB2HSV)
    saturation = hsv[:, :, 1]

    text_mask = ((gray <= min(DESKEW_TEXT_GRAY_MAX, params.dark_threshold + 10)) & (saturation <= DESKEW_TEXT_SATURATION_MAX)).astype(np.uint8)
    if int(text_mask.sum()) < DESKEW_MIN_TEXT_PIXELS:
        return 0.0

    text_mask = cv2.morphologyEx(
        text_mask,
        cv2.MORPH_OPEN,
        cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3)),
    )
    text_mask = cv2.morphologyEx(
        text_mask,
        cv2.MORPH_CLOSE,
        cv2.getStructuringElement(cv2.MORPH_RECT, (DESKEW_HORIZONTAL_CLOSE, 1)),
    )
    if int(text_mask.sum()) < DESKEW_MIN_TEXT_PIXELS:
        return 0.0

    preferred_hint = estimate_line_deskew_hint(text_mask)

    base_score = projection_alignment_score(text_mask)
    best_angle = 0.0
    best_score = base_score

    coarse_angles = np.arange(-DESKEW_MAX_ANGLE, DESKEW_MAX_ANGLE + (DESKEW_COARSE_STEP * 0.5), DESKEW_COARSE_STEP)
    for angle in coarse_angles:
        rotated = rotate_image(text_mask, float(angle), cv2.INTER_NEAREST, 0)
        score = projection_alignment_score(rotated)
        if _deskew_candidate_is_better(float(angle), score, best_angle, best_score, preferred_hint):
            best_angle = float(angle)
            best_score = score

    if preferred_hint is not None:
        hint_start = max(-DESKEW_MAX_ANGLE, preferred_hint - DESKEW_HINT_WINDOW)
        hint_stop = min(DESKEW_MAX_ANGLE, preferred_hint + DESKEW_HINT_WINDOW)
        hint_angles = np.arange(hint_start, hint_stop + (DESKEW_HINT_STEP * 0.5), DESKEW_HINT_STEP)
        for angle in hint_angles:
            rotated = rotate_image(text_mask, float(angle), cv2.INTER_NEAREST, 0)
            score = projection_alignment_score(rotated)
            if _deskew_candidate_is_better(float(angle), score, best_angle, best_score, preferred_hint):
                best_angle = float(angle)
                best_score = score

    fine_start = max(-DESKEW_MAX_ANGLE, best_angle - DESKEW_COARSE_STEP)
    fine_stop = min(DESKEW_MAX_ANGLE, best_angle + DESKEW_COARSE_STEP)
    fine_angles = np.arange(fine_start, fine_stop + (DESKEW_FINE_STEP * 0.5), DESKEW_FINE_STEP)
    for angle in fine_angles:
        rotated = rotate_image(text_mask, float(angle), cv2.INTER_NEAREST, 0)
        score = projection_alignment_score(rotated)
        if _deskew_candidate_is_better(float(angle), score, best_angle, best_score, preferred_hint):
            best_angle = float(angle)
            best_score = score

    if preferred_hint is not None and abs(best_angle) < DESKEW_MIN_CORRECTION and abs(preferred_hint) >= DESKEW_HINT_MIN_CORRECTION:
        hinted_rotated = rotate_image(text_mask, preferred_hint, cv2.INTER_NEAREST, 0)
        hinted_score = projection_alignment_score(hinted_rotated)
        if hinted_score >= base_score * DESKEW_HINT_ACCEPT_FLOOR:
            best_angle = float(preferred_hint)
            best_score = hinted_score

    if abs(best_angle) < DESKEW_MIN_CORRECTION:
        return 0.0
    if best_score <= base_score * DESKEW_MIN_SCORE_GAIN:
        if preferred_hint is not None and abs(best_angle - preferred_hint) <= 0.2 and best_score >= base_score * DESKEW_HINT_ACCEPT_FLOOR:
            return best_angle
        return 0.0
    return best_angle


def build_preserve_and_halftone_masks(image_rgb: np.ndarray, params: PipelineParams, *, verbose: bool = True) -> tuple[np.ndarray, np.ndarray]:
    gray, saturation, value, blackhat, chromatic_core, neutral_core = compute_content_cores(image_rgb, params)
    neutral_core, chromatic_core, halftone_region_mask = analyze_halftone_background_dots(
        neutral_core,
        chromatic_core,
        gray,
        saturation,
        blackhat,
        params,
        verbose=verbose,
    )
    preserve_core = neutral_core | chromatic_core
    dilation_size = max(1, params.preserve_dilate * 2 + 1)
    dilation_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (dilation_size, dilation_size))
    preserve_mask = cv2.dilate(preserve_core.astype(np.uint8), dilation_kernel).astype(bool)
    return preserve_mask, halftone_region_mask


def build_preserve_mask(image_rgb: np.ndarray, params: PipelineParams) -> np.ndarray:
    preserve_mask, _ = build_preserve_and_halftone_masks(image_rgb, params)
    return preserve_mask


def analyze_halftone_background_dots(
    neutral_core: np.ndarray,
    chromatic_core: np.ndarray,
    gray: np.ndarray,
    saturation: np.ndarray,
    blackhat: np.ndarray,
    params: PipelineParams,
    *,
    verbose: bool = True,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    candidate_mask = (
        neutral_core
        & (gray >= HALFTONE_DOT_MIN_GRAY)
        & (saturation <= HALFTONE_DOT_MAX_SATURATION)
        & (blackhat > params.blackhat_threshold)
    )
    empty_region = np.zeros_like(neutral_core)
    if int(candidate_mask.sum()) < 2000:
        return neutral_core, chromatic_core, empty_region

    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(candidate_mask.astype(np.uint8), connectivity=8)
    if num_labels <= 1:
        return neutral_core, chromatic_core, empty_region

    areas = stats[:, cv2.CC_STAT_AREA].astype(np.int32)
    small_labels = areas <= HALFTONE_DOT_MAX_AREA
    small_labels[0] = False
    if not np.any(small_labels):
        return neutral_core, chromatic_core, empty_region

    # Phase 1: Global trigger — check if ALL small bright dots are spatially
    # distributed enough to indicate a halftone/dithered background.
    all_small_mask = small_labels[np.asarray(labels, dtype=np.intp)]
    block_counts: list[int] = []
    height, width = all_small_mask.shape
    for y in range(0, height, HALFTONE_BLOCK_SIZE):
        for x in range(0, width, HALFTONE_BLOCK_SIZE):
            block_counts.append(int(all_small_mask[y:y + HALFTONE_BLOCK_SIZE, x:x + HALFTONE_BLOCK_SIZE].sum()))

    if not block_counts:
        return neutral_core, chromatic_core, empty_region

    counts = np.array(block_counts, dtype=np.int32)
    if int((counts > HALFTONE_TRIGGER_BLOCK_LEVEL).sum()) < HALFTONE_TRIGGER_BLOCK_COUNT:
        return neutral_core, chromatic_core, empty_region

    # Additional trigger: dithered pages have a disproportionate amount of
    # mid-gray neutral pixels (150..228) compared to dark text pixels (<150).
    # Normal scans have roughly equal amounts (mg/dark < 1).  Dithered pages
    # have mg/dark >> 1 because the raster pattern creates many mid-gray hits.
    mid_gray_px = int((neutral_core & (gray >= HALFTONE_DOT_REMOVAL_MIN_GRAY) & (gray < HALFTONE_DOT_MIN_GRAY)).sum())
    dark_px = int((neutral_core & (gray < HALFTONE_DOT_REMOVAL_MIN_GRAY)).sum())
    if dark_px > 0 and mid_gray_px / dark_px < HALFTONE_TRIGGER_MID_DARK_RATIO:
        return neutral_core, chromatic_core, empty_region

    # Phase 2: Halftone confirmed.  Build the halftone region from the bright
    # trigger dots, then remove ALL light neutral-core pixels that fall
    # inside that region — including darker raster dots that did not meet the
    # strict brightness threshold used for the trigger.
    region_density = cv2.GaussianBlur(all_small_mask.astype(np.float32), (0, 0), sigmaX=HALFTONE_REGION_SIGMA, sigmaY=HALFTONE_REGION_SIGMA)
    halftone_region_mask = region_density >= HALFTONE_REGION_DENSITY_THRESHOLD
    # Close the region mask at a fixed small resolution to avoid O(n*k^2)
    # cost from a large kernel on a high-resolution image.  At HALFTONE_CLOSE_SCALE_MAX
    # pixels, the fixed 61-px kernel corresponds to ~2% of the image dimension,
    # which is enough to bridge gaps between sparsely-dotted alternating rows.
    h_orig, w_orig = halftone_region_mask.shape[:2]
    max_side = max(h_orig, w_orig)
    close_scale = min(1.0, HALFTONE_CLOSE_SCALE_MAX / max_side)
    ch, cw = max(1, int(round(h_orig * close_scale))), max(1, int(round(w_orig * close_scale)))
    mask_small = cv2.resize(halftone_region_mask.astype(np.uint8), (cw, ch), interpolation=cv2.INTER_NEAREST)
    region_close_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (HALFTONE_REGION_CLOSE_PX, HALFTONE_REGION_CLOSE_PX))
    mask_closed_small = cv2.morphologyEx(mask_small, cv2.MORPH_CLOSE, region_close_kernel)
    halftone_region_mask = cv2.resize(mask_closed_small, (w_orig, h_orig), interpolation=cv2.INTER_NEAREST).astype(bool)
    if float(halftone_region_mask.mean()) < HALFTONE_REGION_MIN_COVERAGE:
        return neutral_core, chromatic_core, empty_region

    # Remove neutral-core pixels inside the halftone region.
    # Light dots (gray >= 150) are ALWAYS dithering artifacts and must be
    # removed completely — partial removal causes visible Moiré patterns.
    # Dark fragments are analysed separately in Step 2 with text protection.

    # Build a "strong text" mask for Step 2 (dark fragment analysis only).
    strong_text = halftone_region_mask & neutral_core & (gray < HALFTONE_DOT_REMOVAL_MIN_GRAY)
    text_protect_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    text_protect_zone = cv2.dilate(strong_text.astype(np.uint8), text_protect_kernel).astype(bool)

    # Step 1: remove ALL lighter raster dots unconditionally to avoid Moiré.
    neutral_drop = halftone_region_mask & neutral_core & (gray >= HALFTONE_DOT_REMOVAL_MIN_GRAY)

    # Step 2: after removing the light dots, re-analyse the remaining dark neutral
    # pixels.  Clusters that were merged via connectivity now fragment into small
    # isolated components — these are dark dithering dots, not text strokes.
    # However, protect fragments that are elongated (aspect ratio > 2) or that
    # touch the text protection zone, as these are likely stroke segments.
    surviving_neutral = (neutral_core & halftone_region_mask & (~neutral_drop)).astype(np.uint8)
    if int(surviving_neutral.sum()) > 0:
        n_neut, neut_labels, neut_stats, _ = cv2.connectedComponentsWithStats(surviving_neutral, connectivity=8)
        if n_neut > 1:
            neut_areas = neut_stats[:, cv2.CC_STAT_AREA].astype(np.int32)
            neut_widths = neut_stats[:, cv2.CC_STAT_WIDTH].astype(np.int32)
            neut_heights = neut_stats[:, cv2.CC_STAT_HEIGHT].astype(np.int32)
            neut_short = np.minimum(neut_widths, neut_heights).astype(np.float32)
            neut_long = np.maximum(neut_widths, neut_heights).astype(np.float32)
            neut_aspect = neut_long / np.maximum(neut_short, 1.0)
            # A component is a dithering dot only if it is small AND compact
            small_neut = (neut_areas <= HALFTONE_CHROMATIC_DOT_MAX_AREA) & (neut_aspect < 2.0)
            small_neut[0] = False
            if np.any(small_neut):
                # Additionally protect small components that touch the text zone
                neut_label_arr = np.asarray(neut_labels, dtype=np.intp)
                touching_text = np.bincount(
                    neut_label_arr[text_protect_zone & (surviving_neutral > 0)].ravel(),
                    minlength=n_neut,
                ) > 0
                small_neut = small_neut & (~touching_text)
                if np.any(small_neut):
                    neutral_drop = neutral_drop | small_neut[neut_label_arr]

    # Also remove small chromatic connected-components inside the halftone
    # region — these are CMYK dithering dots with slight colour tint, not
    # real coloured content like logos or stamps.
    chromatic_in_region = (chromatic_core & halftone_region_mask).astype(np.uint8)
    chromatic_drop = np.zeros_like(chromatic_core)
    if int(chromatic_in_region.sum()) > 0:
        n_chrom, chrom_labels, chrom_stats, _ = cv2.connectedComponentsWithStats(chromatic_in_region, connectivity=8)
        if n_chrom > 1:
            chrom_areas = chrom_stats[:, cv2.CC_STAT_AREA].astype(np.int32)
            chrom_widths = chrom_stats[:, cv2.CC_STAT_WIDTH].astype(np.int32)
            chrom_heights = chrom_stats[:, cv2.CC_STAT_HEIGHT].astype(np.int32)
            chrom_short = np.minimum(chrom_widths, chrom_heights).astype(np.float32)
            chrom_long = np.maximum(chrom_widths, chrom_heights).astype(np.float32)
            chrom_aspect = chrom_long / np.maximum(chrom_short, 1.0)
            small_chrom = (chrom_areas <= HALFTONE_CHROMATIC_DOT_MAX_AREA) & (chrom_aspect < 2.0)
            small_chrom[0] = False
            if np.any(small_chrom):
                chrom_label_arr = np.asarray(chrom_labels, dtype=np.intp)
                touching_text_chrom = np.bincount(
                    chrom_label_arr[text_protect_zone & (chromatic_in_region > 0)].ravel(),
                    minlength=n_chrom,
                ) > 0
                small_chrom = small_chrom & (~touching_text_chrom)
                if np.any(small_chrom):
                    chromatic_drop = small_chrom[chrom_label_arr]

    neutral_removed = int(neutral_drop.sum())
    chromatic_removed = int(chromatic_drop.sum())
    if verbose and neutral_removed + chromatic_removed > 0:
        print(f"  [halftone] removed {neutral_removed} neutral + {chromatic_removed} chromatic raster pixels")
    return neutral_core & (~neutral_drop), chromatic_core & (~chromatic_drop), halftone_region_mask


def filter_bleedthrough(preserve_mask: np.ndarray, image_rgb: np.ndarray, params: PipelineParams) -> np.ndarray:
    """Remove faint areas from preserve_mask that are likely bleed-through from the reverse side.

    Strong content (very dark or highly saturated) is always kept.  Weak content
    (lighter gray, low saturation) is only kept if it lies within a dilation zone
    around strong content — i.e. it is anti-aliasing or adjacent detail, not a
    separate bleed-through region.
    """
    gray = rgb_to_gray(image_rgb)
    hsv = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2HSV)
    saturation = hsv[:, :, 1]

    strong = preserve_mask & (
        (gray < params.bleedthrough_strong_gray)
        | (saturation > params.color_saturation_threshold)
    )

    img_diag = int(np.sqrt(image_rgb.shape[0] ** 2 + image_rgb.shape[1] ** 2))
    radius = max(7, img_diag // 150)
    ksize = radius * 2 + 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ksize, ksize))
    strong_zone = cv2.dilate(strong.astype(np.uint8), kernel).astype(bool)

    filtered = preserve_mask & strong_zone

    removed = int(preserve_mask.sum() - filtered.sum())
    if removed > 0:
        pct = 100.0 * removed / max(int(preserve_mask.sum()), 1)
        print(f"  [bleedthrough] removed {removed} pixels ({pct:.1f}%) from preserve mask")

    return filtered


def estimate_paper_background(image_rgb: np.ndarray, preserve_mask: np.ndarray, params: PipelineParams) -> tuple[np.ndarray, np.ndarray]:
    inpaint_mask = (preserve_mask.astype(np.uint8) * 255)
    image_bgr = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2BGR)
    filled_bgr = cv2.inpaint(image_bgr, inpaint_mask, 5, cv2.INPAINT_TELEA)
    filled_rgb = cv2.cvtColor(filled_bgr, cv2.COLOR_BGR2RGB)
    sigma = max(6.0, max(image_rgb.shape[:2]) / params.background_sigma_divisor)
    smooth_rgb = cv2.GaussianBlur(filled_rgb, (0, 0), sigmaX=sigma, sigmaY=sigma)
    return smooth_rgb, rgb_to_gray(smooth_rgb)


def normalize_background(image_rgb: np.ndarray, preserve_mask: np.ndarray, paper_gray: np.ndarray, params: PipelineParams) -> np.ndarray:
    scale = params.target_paper_value / np.maximum(paper_gray.astype(np.float32), 1.0)
    scale = np.clip(scale, 1.0, params.max_brightening)
    normalized = clamp_uint8(image_rgb.astype(np.float32) * scale[:, :, None])
    output = image_rgb.copy()
    output[~preserve_mask] = normalized[~preserve_mask]
    return output


def detect_crease_mask(image_rgb: np.ndarray, preserve_mask: np.ndarray, params: PipelineParams) -> np.ndarray:
    gray = rgb_to_gray(image_rgb)
    hsv = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2HSV)
    saturation = hsv[:, :, 1]
    sigma = max(2.0, max(image_rgb.shape[:2]) / 180.0)
    local_background = cv2.GaussianBlur(gray, (0, 0), sigmaX=sigma, sigmaY=sigma)
    darkness = local_background.astype(np.int16) - gray.astype(np.int16)
    candidate = (
        (~preserve_mask)
        & (gray > params.crease_min_gray)
        & (saturation < params.crease_max_saturation)
        & (darkness > params.crease_darkness)
    )
    horizontal_length = odd(max(25, image_rgb.shape[1] // params.horizontal_kernel_divisor))
    horizontal_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (horizontal_length, 3))
    refined = cv2.morphologyEx(candidate.astype(np.uint8), cv2.MORPH_CLOSE, horizontal_kernel)
    refined = cv2.morphologyEx(refined, cv2.MORPH_OPEN, horizontal_kernel)
    return refined.astype(bool)


def remove_creases(image_rgb: np.ndarray, crease_mask: np.ndarray) -> np.ndarray:
    if not np.any(crease_mask):
        return image_rgb
    image_bgr = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2BGR)
    repaired_bgr = cv2.inpaint(image_bgr, crease_mask.astype(np.uint8) * 255, 5, cv2.INPAINT_TELEA)
    return cv2.cvtColor(repaired_bgr, cv2.COLOR_BGR2RGB)


def apply_halftone_background_fill(
    image_rgb: np.ndarray,
    reference_rgb: np.ndarray,
    preserve_mask: np.ndarray,
    halftone_region_mask: np.ndarray,
    params: PipelineParams,
) -> tuple[np.ndarray, np.ndarray]:
    """Replace dithered background with a smooth average-color fill.

    Returns (filled_image, fill_mask) where fill_mask indicates which pixels
    were actually replaced.
    """
    if not np.any(halftone_region_mask):
        return image_rgb, np.zeros(image_rgb.shape[:2], dtype=bool)

    # Fill halftone-region pixels that are NOT dark content strokes.
    # Light pixels inside the preserve_mask (raster dots kept by dilation)
    # are also replaced so the dithered pattern disappears completely.
    reference_gray_u8 = rgb_to_gray(reference_rgb)
    real_content = preserve_mask & (reference_gray_u8 < HALFTONE_DOT_REMOVAL_MIN_GRAY)

    # Build the fill region: widen the halftone region mask to catch
    # lightly-dotted areas at the boundary of shaded zones.
    region_widen_size = odd(max(9, int(HALFTONE_FILL_SIGMA * HALFTONE_REGION_WIDEN_SIGMA_FACTOR)))
    region_widen_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (region_widen_size, region_widen_size))
    fill_region = cv2.dilate(halftone_region_mask.astype(np.uint8), region_widen_kernel).astype(bool)

    fill_mask = fill_region & (~real_content)
    if not np.any(fill_mask):
        return image_rgb, np.zeros(image_rgb.shape[:2], dtype=bool)

    # Build a smooth background color map from the original page:
    # 1. Inpaint real content strokes so they do not bias the color estimate.
    # 2. Median-blur the inpainted result to atomise isolated halftone dots
    #    before Gaussian smoothing — periodic dot seeds would otherwise create
    #    a low-amplitude ripple even after a wide Gaussian.
    # 3. Apply a single strong Gaussian large enough to fully suppress the
    #    halftone frequency at the scan resolution.
    reference_bgr = cv2.cvtColor(reference_rgb, cv2.COLOR_RGB2BGR)
    color_seed_bgr = cv2.inpaint(reference_bgr, real_content.astype(np.uint8) * 255, 5, cv2.INPAINT_TELEA)
    color_seed = cv2.cvtColor(color_seed_bgr, cv2.COLOR_BGR2RGB)
    # Median kernel: odd, at least 15px, scales with fill sigma.
    median_ksize = odd(max(15, int(HALFTONE_FILL_SIGMA * 0.3)))
    color_seed_median = cv2.medianBlur(color_seed, median_ksize)
    target_rgb = cv2.GaussianBlur(
        color_seed_median.astype(np.float32),
        (0, 0),
        sigmaX=HALFTONE_FILL_SIGMA,
        sigmaY=HALFTONE_FILL_SIGMA,
    )

    # Snap the smoothed fill to a per-region flat value to reduce the number of
    # unique gray levels in the output.  Each connected background zone in
    # fill_mask gets its own representative gray (the mode of the Gaussian-estimated
    # pixels within that region after mapping to 16 levels).  This produces
    # near-flat zones that compress well with 16-level PNG quantization.
    # Small fragments (< HALFTONE_SNAP_MIN_PX px) keep the smooth Gaussian value
    # to avoid sharp colour jumps at thin boundary strips near text strokes.
    target_gray = rgb_to_gray(np.clip(np.rint(target_rgb), 0, 255).astype(np.uint8))
    fill_mask_u8 = fill_mask.astype(np.uint8)
    n_labels, label_img, label_stats, _ = cv2.connectedComponentsWithStats(fill_mask_u8, connectivity=8)
    snap_gray = target_gray.copy()
    if n_labels > 1:
        areas = label_stats[:, cv2.CC_STAT_AREA]
        label_flat = label_img.ravel().astype(np.int32)
        gray_flat = target_gray.ravel().astype(np.float32)
        # Vectorised per-region mean: sum and count per label via bincount
        label_sum = np.bincount(label_flat, weights=gray_flat, minlength=n_labels)
        label_cnt = np.bincount(label_flat, minlength=n_labels).astype(np.float32)
        label_cnt[label_cnt == 0] = 1.0  # avoid divide-by-zero for background label
        label_mean = label_sum / label_cnt  # shape: (n_labels,)
        # Snap large regions to nearest 16-level palette value
        q16_arr = np.rint(label_mean * 15.0 / 255.0).astype(np.int32).clip(0, 15)
        snapped_arr = (q16_arr * 255 // 15).astype(np.uint8)  # exact palette levels
        large_mask = (areas >= HALFTONE_SNAP_MIN_PX)
        large_mask[0] = False  # never snap background label
        # Build a per-pixel snap value: only apply to large regions
        snap_value_per_label = np.where(large_mask, snapped_arr, 0).astype(np.uint8)
        is_large_pixel = large_mask[label_flat].reshape(label_img.shape)
        snap_gray[is_large_pixel] = snap_value_per_label[label_img[is_large_pixel]]
    snap_fill = np.stack([snap_gray, snap_gray, snap_gray], axis=2)

    output = image_rgb.copy()
    output[fill_mask] = snap_fill[fill_mask]
    return output, fill_mask


def whiten_background(
    image_rgb: np.ndarray,
    preserve_mask: np.ndarray,
    params: PipelineParams,
    preserve_background_mask: np.ndarray | None = None,
) -> np.ndarray:
    """Set every non-content pixel to pure white (255, 255, 255).

    Core content (text, logos, signatures) is always preserved.  The halo around
    core content is also preserved, *unless* the pixel is too bright to be
    antialiasing (gray >= 240), in which case it is also forced to white.
    This ensures a perfectly uniform white background while keeping soft text edges.
    """
    halo_size = max(1, params.white_halo_dilate * 2 + 1)
    halo_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (halo_size, halo_size))
    protected_content = cv2.dilate(preserve_mask.astype(np.uint8), halo_kernel).astype(bool)
    protected_background = preserve_background_mask if preserve_background_mask is not None else np.zeros_like(preserve_mask)
    protected = protected_content | protected_background
    gray = rgb_to_gray(image_rgb)
    hsv = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2HSV)
    saturation = hsv[:, :, 1]

    bright_neutral = protected_content & (gray >= params.white_threshold) & (saturation <= params.white_max_saturation)
    must_whiten = (~protected) | bright_neutral
    output = image_rgb.copy()
    output[must_whiten] = 255
    return output


def blacken_text(image_rgb: np.ndarray, preserve_mask: np.ndarray, params: PipelineParams) -> np.ndarray:
    """Force very dark, low-saturation content pixels to pure black (0, 0, 0).

    This restores crisp black text that may have been slightly brightened by
    scanning or background normalisation.  The threshold is intentionally kept
    conservative so antialiased edge pixels stay soft instead of making glyphs
    look artificially bold. Only achromatic (low-saturation) pixels are
    affected so that dark colored content (logos, stamps) is not changed.
    """
    gray = rgb_to_gray(image_rgb)
    hsv = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2HSV)
    saturation = hsv[:, :, 1]

    is_dark_text = preserve_mask & (gray < params.blacken_gray_max) & (saturation < 40)
    if not np.any(is_dark_text):
        return image_rgb

    output = image_rgb.copy()
    output[is_dark_text] = 0
    return output


def optimize_image(image_rgb: np.ndarray, longest_side: int, params: PipelineParams) -> tuple[np.ndarray, np.ndarray, bool]:
    resized = resize_longest_side(image_rgb, longest_side)
    deskew_angle = estimate_text_deskew_angle(resized, params)
    if deskew_angle:
        print(f"  [deskew] rotated page by {deskew_angle:.2f} degrees")
        resized = rotate_image(resized, deskew_angle, cv2.INTER_LINEAR, (255, 255, 255))
    preserve_mask, halftone_region_mask = build_preserve_and_halftone_masks(resized, params)
    is_halftone = False  # skip full-res branch; halftone fill runs at working resolution in the normal path below

    # Dithered / halftone pages: process at FULL resolution so the background
    # can be reconstructed into a smooth fill before downscaling.
    if is_halftone:
        full_res = image_rgb
        if deskew_angle:
            full_res = rotate_image(full_res, deskew_angle, cv2.INTER_LINEAR, (255, 255, 255))

        full_preserve_mask, full_halftone_region_mask = build_preserve_and_halftone_masks(full_res, params, verbose=False)
        full_preserve_mask = filter_bleedthrough(full_preserve_mask, full_res, params)
        filled_full, full_fill_mask = apply_halftone_background_fill(full_res, full_res, full_preserve_mask, full_halftone_region_mask, params)
        whitened_full = whiten_background(filled_full, full_preserve_mask, params, preserve_background_mask=full_fill_mask)
        full_result = blacken_text(whitened_full, full_preserve_mask, params)

        result = resize_longest_side(full_result, longest_side)
        orig_px = max(full_res.shape[:2])
        out_px = max(result.shape[:2])
        print(f"  [halftone] dithered page detected \u2014 processed at {orig_px}px, output {out_px}px")
        # Build preserve mask at output resolution for codec metrics.
        preserve_mask, _ = build_preserve_and_halftone_masks(result, params, verbose=False)
        preserve_mask = filter_bleedthrough(preserve_mask, result, params)
        return result, preserve_mask, True

    preserve_mask = filter_bleedthrough(preserve_mask, resized, params)
    _, paper_gray = estimate_paper_background(resized, preserve_mask, params)
    normalized = normalize_background(resized, preserve_mask, paper_gray, params)
    crease_mask = detect_crease_mask(normalized, preserve_mask, params)
    repaired = remove_creases(normalized, crease_mask)
    halftone_filled, halftone_fill_mask = apply_halftone_background_fill(repaired, resized, preserve_mask, halftone_region_mask, params)
    whitened = whiten_background(halftone_filled, preserve_mask, params, preserve_background_mask=halftone_fill_mask)
    result = blacken_text(whitened, preserve_mask, params)
    return result, preserve_mask, False


def masked_ssim(reference_rgb: np.ndarray, candidate_rgb: np.ndarray, preserve_mask: np.ndarray) -> float:
    reference_gray = rgb_to_gray(reference_rgb).copy()
    candidate_gray = rgb_to_gray(candidate_rgb).copy()
    reference_gray[~preserve_mask] = 255
    candidate_gray[~preserve_mask] = 255
    return float(structural_similarity(reference_gray, candidate_gray, data_range=255))


def masked_mae(reference_rgb: np.ndarray, candidate_rgb: np.ndarray, preserve_mask: np.ndarray) -> float:
    if not np.any(preserve_mask):
        return 0.0
    difference = np.abs(reference_rgb.astype(np.int16) - candidate_rgb.astype(np.int16)).mean(axis=2)
    return float(difference[preserve_mask].mean())


def row_deviation_p95(image_rgb: np.ndarray, preserve_mask: np.ndarray) -> float:
    background_mask = ~cv2.dilate(preserve_mask.astype(np.uint8), np.ones((5, 5), dtype=np.uint8)).astype(bool)
    gray = rgb_to_gray(image_rgb).astype(np.float32)
    weights = background_mask.sum(axis=1)
    valid_rows = weights > (image_rgb.shape[1] * 0.25)
    if not np.any(valid_rows):
        return 0.0
    row_means = np.zeros(image_rgb.shape[0], dtype=np.float32)
    row_means[valid_rows] = (gray[valid_rows] * background_mask[valid_rows]).sum(axis=1) / weights[valid_rows]
    row_means = row_means[valid_rows]
    return float(np.percentile(np.abs(row_means - np.median(row_means)), 95))


def background_metrics(image_rgb: np.ndarray, preserve_mask: np.ndarray) -> tuple[float, float]:
    background_mask = ~cv2.dilate(preserve_mask.astype(np.uint8), np.ones((5, 5), dtype=np.uint8)).astype(bool)
    if not np.any(background_mask):
        return 255.0, 1.0
    gray = rgb_to_gray(image_rgb).astype(np.float32)
    mean_brightness = float(gray[background_mask].mean())
    white_fraction = float((gray[background_mask] >= 252).mean())
    return mean_brightness, white_fraction


def score_candidate(preserve_ssim: float, preserve_mae: float, background_mean: float, white_fraction: float, row_dev: float) -> float:
    preserve_penalty = max(0.0, 0.992 - preserve_ssim) * 12000.0
    return (
        preserve_ssim * 1800.0
        - preserve_mae * 30.0
        + background_mean * 3.1
        + white_fraction * 160.0
        - row_dev * 35.0
        - preserve_penalty
    )


def build_benchmark_grid() -> list[PipelineParams]:
    grid: list[PipelineParams] = []
    for dark_threshold, blackhat_threshold, preserve_dilate, crease_darkness, white_threshold, bg_divisor in itertools.product(
        [194, 200],
        [12, 15],
        [2, 3],
        [8, 11],
        [230, 234],
        [30.0, 34.0],
    ):
        grid.append(
            PipelineParams(
                dark_threshold=dark_threshold,
                blackhat_threshold=blackhat_threshold,
                preserve_dilate=preserve_dilate,
                crease_darkness=crease_darkness,
                white_threshold=white_threshold,
                background_sigma_divisor=bg_divisor,
            )
        )
    return grid


def benchmark_resolutions(image_rgb: np.ndarray, baseline_params: PipelineParams) -> list[dict[str, float]]:
    original_longest = max(image_rgb.shape[:2])
    preserve_mask = build_preserve_mask(image_rgb, baseline_params)
    candidates = sorted({side for side in [1600, 1800, 2000, 2200, 2400, 2600, 2800, 3000, original_longest] if side <= original_longest})
    results: list[dict[str, float]] = []
    for longest_side in candidates:
        if longest_side == original_longest:
            restored = image_rgb
        else:
            reduced = resize_longest_side(image_rgb, longest_side)
            restored = cv2.resize(reduced, (image_rgb.shape[1], image_rgb.shape[0]), interpolation=cv2.INTER_LANCZOS4)
        preserve_ssim = masked_ssim(image_rgb, restored, preserve_mask)
        preserve_mae = masked_mae(image_rgb, restored, preserve_mask)
        results.append(
            {
                "longest_side": float(longest_side),
                "preserve_ssim": preserve_ssim,
                "preserve_mae": preserve_mae,
            }
        )
    return results


def recommend_longest_side(image_rgb: np.ndarray, baseline_params: PipelineParams) -> int:
    resolution_results = benchmark_resolutions(image_rgb, baseline_params)
    accepted = [
        item
        for item in resolution_results
        if item["preserve_ssim"] >= 0.998 and item["preserve_mae"] <= 3.5
    ]
    if accepted:
        return int(min(accepted, key=lambda item: item["longest_side"])["longest_side"])
    return int(max(image_rgb.shape[:2]))


def benchmark_pipeline(image_rgb: np.ndarray, longest_side: int) -> list[BenchmarkResult]:
    reference = resize_longest_side(image_rgb, longest_side)
    results: list[BenchmarkResult] = []
    for params in build_benchmark_grid():
        processed, preserve_mask, _ = optimize_image(image_rgb, longest_side, params)
        preserve_ssim = masked_ssim(reference, processed, preserve_mask)
        preserve_mae = masked_mae(reference, processed, preserve_mask)
        background_mean, white_fraction = background_metrics(processed, preserve_mask)
        row_dev = row_deviation_p95(processed, preserve_mask)
        score = score_candidate(preserve_ssim, preserve_mae, background_mean, white_fraction, row_dev)
        results.append(
            BenchmarkResult(
                longest_side=longest_side,
                params=params,
                preserve_ssim=preserve_ssim,
                preserve_mae=preserve_mae,
                background_mean=background_mean,
                white_fraction=white_fraction,
                row_deviation_p95=row_dev,
                score=score,
            )
        )
    results.sort(key=lambda item: item.score, reverse=True)
    return results


def _measure_codec(payload: bytes, image_rgb: np.ndarray, preserve_mask: np.ndarray, name: str, extension: str) -> CodecResult:
    decoded = decode_image_bytes(payload)
    full_ssim = float(structural_similarity(rgb_to_gray(image_rgb), rgb_to_gray(decoded), data_range=255))
    preserve = masked_ssim(image_rgb, decoded, preserve_mask)
    difference = np.abs(decoded.astype(np.int16) - image_rgb.astype(np.int16)).mean(axis=2)
    p99 = float(np.percentile(difference[preserve_mask], 99)) if np.any(preserve_mask) else 0.0
    return CodecResult(name, extension, payload, len(payload), full_ssim, preserve, p99)


# Supported indexed-PNG palette sizes in ascending order.
# Includes fine steps at the low end so the budget search can find the
# smallest palette that still fits the target file size.
_PALETTE_STEPS: tuple[int, ...] = (2, 3, 4, 6, 8, 12, 16, 24, 32, 48, 64, 96, 128, 192, 256)


def count_significant_colors(image_rgb: np.ndarray, min_fraction: float = 0.01) -> int:
    """Count significant content colours (non-white pixels only).

    Ignores the white background entirely, then quantises the remaining content
    pixels to 256 MEDIANCUT clusters and counts clusters whose share is >= 1%
    of all content pixels.  This gives the minimum number of palette slots the
    document content actually needs, independent of how large the white margin is.
    """
    content_px = image_rgb[~np.all(image_rgb == 255, axis=2)]
    if len(content_px) <= 1:
        return 1
    MAX_SAMPLE = 65536
    if len(content_px) > MAX_SAMPLE:
        step = max(1, len(content_px) // MAX_SAMPLE)
        sample = content_px[::step][:MAX_SAMPLE]
    else:
        sample = content_px
    q = Image.fromarray(sample.reshape(1, -1, 3)).quantize(colors=256, method=0, dither=0)
    indices = np.array(q, dtype=np.int32).ravel()
    _, counts = np.unique(indices, return_counts=True)
    threshold = max(1, int(len(sample) * min_fraction))
    return int(np.sum(counts >= threshold))


def count_chromatic_colors(image_rgb: np.ndarray, min_fraction: float = 0.02) -> int:
    """Count distinct chromatic (non-grayscale) color groups in content.

    Pixels are considered chromatic when their HSV saturation exceeds 50.
    Returns 0 when less than min_fraction of content pixels are chromatic.
    Used to classify pages as text-only (<=1) vs. color (>1).

    The saturation threshold is intentionally high (50) to exclude scanner
    colour noise that makes achromatic text appear slightly tinted.
    """
    white_mask = np.all(image_rgb == 255, axis=2)
    black_mask = np.all(image_rgb == 0, axis=2)
    content_mask = ~white_mask & ~black_mask
    content_px = image_rgb[content_mask]
    if len(content_px) == 0:
        return 0

    hsv = cv2.cvtColor(content_px.reshape(1, -1, 3), cv2.COLOR_RGB2HSV)
    saturation = hsv[0, :, 1]
    chromatic_mask = saturation > 50

    chromatic_ratio = float(chromatic_mask.mean())
    if chromatic_ratio < min_fraction:
        return 0

    chromatic_px = content_px[chromatic_mask]
    if len(chromatic_px) < 2:
        return len(chromatic_px)

    MAX_SAMPLE = 32768
    if len(chromatic_px) > MAX_SAMPLE:
        step = max(1, len(chromatic_px) // MAX_SAMPLE)
        sample = chromatic_px[::step][:MAX_SAMPLE]
    else:
        sample = chromatic_px
    q = Image.fromarray(sample.reshape(1, -1, 3)).quantize(colors=32, method=0, dither=0)
    indices = np.array(q, dtype=np.int32).ravel()
    _, counts = np.unique(indices, return_counts=True)
    threshold = max(1, int(len(sample) * 0.02))
    return int(np.sum(counts >= threshold))


def _ceil_palette(n: int) -> int:
    """Return the smallest entry in _PALETTE_STEPS that is >= n."""
    for s in _PALETTE_STEPS:
        if s >= n:
            return s
    return 256


def _try_indexed_png(image_rgb: np.ndarray, preserve_mask: np.ndarray) -> CodecResult | None:
    """Palette-quantised PNG sized to the image's actual colour complexity.

    Scans the image to count significant colours, then tries the smallest
    matching palette step first.  Steps up if SSIM is still below 0.990
    (e.g. complex logos or photographic elements with many intermediate tones).
    """
    n_sig = count_significant_colors(image_rgb)
    start = _ceil_palette(n_sig + 1)  # +1 for the reserved white slot
    start_idx = _PALETTE_STEPS.index(start)
    print(f"  [color-scan] {n_sig} significant content colour(s) → starting palette at {start}")

    for colors in _PALETTE_STEPS[start_idx:]:
        payload = save_indexed_png_bytes(image_rgb, colors=colors)
        result = _measure_codec(payload, image_rgb, preserve_mask, f"png8-{colors}", ".png")
        if result.preserve_ssim >= 0.990:
            return result
    return None


def choose_codec_for_budget(image_rgb: np.ndarray, preserve_mask: np.ndarray, max_bytes: int,
                            min_ssim: float = 0.930, budget_factor: float = 1.0) -> CodecResult:
    """Find the smallest PNG variant whose size <= budget and SSIM >= min_ssim.

    *budget_factor* controls how far beyond *max_bytes* the search may go:
    - 1.0 for text-only pages (strict limit).
    - Up to 3.0 for colour pages (relaxed, only if needed for good SSIM).

    Search order:
      1. Lossless PNG (perfect quality) – within base budget.
      2. Indexed PNG from n_sig upward – pick largest that fits base budget.
      3. If colour page and nothing acceptable within base budget – expand up
         to max_bytes * budget_factor and try again.
      4. Indexed PNG downward / last resort.
    All outputs are .png.
    """
    base_max = max_bytes
    hard_max = int(max_bytes * budget_factor)

    # Lossless PNG: perfect quality, try first
    lossless = save_image_bytes(image_rgb, "PNG", optimize=True)
    if len(lossless) <= base_max:
        return CodecResult("png", ".png", lossless, len(lossless), 1.0, 1.0, 0.0)

    n_sig = count_significant_colors(image_rgb)
    start = _ceil_palette(n_sig + 1)
    start_idx = _PALETTE_STEPS.index(start)
    print(f"  [color-scan] {n_sig} significant content colour(s) -> starting palette at {start}")

    def _sweep_up(limit: int) -> CodecResult | None:
        best: CodecResult | None = None
        for colors in _PALETTE_STEPS[start_idx:]:
            payload = save_indexed_png_bytes(image_rgb, colors=colors)
            if len(payload) <= limit:
                result = _measure_codec(payload, image_rgb, preserve_mask, f"png8-{colors}", ".png")
                if result.preserve_ssim >= min_ssim:
                    best = result
            else:
                break
        return best

    def _sweep_down(limit: int) -> CodecResult | None:
        for colors in reversed(_PALETTE_STEPS[:start_idx]):
            payload = save_indexed_png_bytes(image_rgb, colors=colors)
            result = _measure_codec(payload, image_rgb, preserve_mask, f"png8-{colors}", ".png")
            if len(payload) <= limit and result.preserve_ssim >= min_ssim:
                return result
        return None

    # Phase 1: fit within base budget
    best = _sweep_up(base_max)
    if best is not None:
        return best

    best = _sweep_down(base_max)
    if best is not None:
        return best

    # Phase 2: colour-page overflow – try up to hard_max
    if hard_max > base_max:
        print(f"  [budget] base budget too tight – expanding to {hard_max // 1024} KB for colour page")
        best = _sweep_up(hard_max)
        if best is not None:
            return best
        best = _sweep_down(hard_max)
        if best is not None:
            return best

    # Last resort: largest palette that fits the allowed limit
    effective_limit = hard_max
    for colors in reversed(_PALETTE_STEPS):
        payload = save_indexed_png_bytes(image_rgb, colors=colors)
        if len(payload) <= effective_limit:
            return _measure_codec(payload, image_rgb, preserve_mask, f"png8-{colors}", ".png")

    payload = save_indexed_png_bytes(image_rgb, colors=_PALETTE_STEPS[0])
    return _measure_codec(payload, image_rgb, preserve_mask, f"png8-{_PALETTE_STEPS[0]}", ".png")


def choose_codec(image_rgb: np.ndarray, preserve_mask: np.ndarray, requested_format: str) -> CodecResult:
    if requested_format == "png":
        payload = save_image_bytes(image_rgb, "PNG", optimize=True)
        return CodecResult("png", ".png", payload, len(payload), 1.0, 1.0, 0.0)

    payload = save_image_bytes(image_rgb, "PNG", optimize=True)
    return CodecResult("png", ".png", payload, len(payload), 1.0, 1.0, 0.0)


def choose_fixed_png_codec(
    original_rgb: np.ndarray,
    requested_longest_side: int,
    params: PipelineParams,
) -> tuple[CodecResult, np.ndarray, np.ndarray]:
    optimized, preserve_mask, is_halftone = optimize_image(original_rgb, requested_longest_side, params)

    # Dithered / halftone pages: the image is already median-smoothed
    # at full resolution and downscaled by optimize_image.  Just quantize
    # to 4-bit (16-level) grayscale PNG.
    if is_halftone:
        payload = save_monochrome_png_bytes(optimized, colors=16)
        result = _measure_codec(payload, optimized, preserve_mask, "png4-gray16-halftone", ".png")
        print(
            f"  [png-profile] halftone page -> 4-bit grayscale PNG (16 levels) @ {max(optimized.shape[:2])}px"
        )
        return result, optimized, preserve_mask

    analysis = analyze_color_page(optimized, preserve_mask, params)
    color_mode, palette_size, details = estimate_index_palette_size(optimized, preserve_mask, params, analysis=analysis)

    if not color_mode:
        payload = save_monochrome_png_bytes(optimized)
        result = _measure_codec(payload, optimized, preserve_mask, f"png2-gray{PNG_MONO_INDEX_COLORS}", ".png")
        print(
            f"  [png-profile] mono page -> {PNG_MONO_INDEX_COLORS}-color grayscale PNG @ {max(optimized.shape[:2])}px | "
            f"page_ratio={details['chromatic_page_ratio']:.4f} content_ratio={details['chromatic_content_ratio']:.4f}"
        )
        return result, optimized, preserve_mask

    payload = save_clustered_color_png_bytes(optimized, preserve_mask, params, palette_size, analysis=analysis)
    result = _measure_codec(payload, optimized, preserve_mask, f"png8-{palette_size}-clustered", ".png")
    print(
        f"  [png-profile] color page -> indexed PNG {palette_size} colors @ {max(optimized.shape[:2])}px | "
        f"clusters={int(details['chromatic_clusters'])} page_ratio={details['chromatic_page_ratio']:.4f} "
        f"content_ratio={details['chromatic_content_ratio']:.4f}"
    )
    return result, optimized, preserve_mask


def build_output_path(source_path: Path, output_dir: Path | None, extension: str, output_suffix: str) -> Path:
    target_root = output_dir if output_dir is not None else source_path.parent / "optimized_scans"
    target_root.mkdir(parents=True, exist_ok=True)
    return target_root / f"{source_path.stem}{output_suffix}{extension}"


def find_tesseract_cmd() -> str | None:
    local_candidates = [
        Path(__file__).parent / ".venv" / "Tools" / "Tesseract-OCR" / "tesseract.exe",
        Path(__file__).parent / ".venv" / "Scripts" / "tesseract.exe",
    ]
    for candidate in local_candidates:
        if candidate.exists():
            return str(candidate)
    return shutil.which("tesseract")


def build_combined_pdf_path(output_paths: Sequence[Path], ocr: bool = False) -> Path:
    if not output_paths:
        raise ValueError("No output paths available for PDF generation.")
    suffix = "_ocr" if ocr else ""
    return output_paths[0].parent / f"optimized_scans_combined{suffix}.pdf"


def build_reference_pdf_path(reference_path: Path, temporary_suffix: str = "") -> Path:
    return reference_path.with_name(f"{reference_path.stem}{temporary_suffix}.pdf")


def chromatic_page_ratio(image_rgb: np.ndarray) -> float:
    white_mask = np.all(image_rgb >= 250, axis=2)
    hsv = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2HSV)
    chromatic_mask = (~white_mask) & (hsv[:, :, 1] > 50)
    return float(chromatic_mask.mean())


def pdf_asset_should_use_color(image_rgb: np.ndarray) -> bool:
    white_mask = np.all(image_rgb >= 250, axis=2)
    content_mask = ~white_mask
    if not np.any(content_mask):
        return False

    hsv = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2HSV)
    chromatic_mask = content_mask & (hsv[:, :, 1] > 45)
    chromatic_pixels = int(chromatic_mask.sum())
    if chromatic_pixels == 0:
        return False

    content_pixels = int(content_mask.sum())
    chromatic_content_ratio = float(chromatic_pixels / max(content_pixels, 1))
    if chromatic_content_ratio >= PDF_COLOR_MIN_CONTENT_RATIO:
        return True

    num_labels, _labels, stats, _centroids = cv2.connectedComponentsWithStats(chromatic_mask.astype(np.uint8), connectivity=8)
    largest_component_area = int(stats[1:, cv2.CC_STAT_AREA].max()) if num_labels > 1 else 0
    return chromatic_pixels >= PDF_COLOR_MIN_PIXEL_COUNT or largest_component_area >= PDF_COLOR_MIN_COMPONENT_AREA


def save_pdf_page_asset(image_path: Path, asset_dir: Path) -> Path:
    with Image.open(image_path) as image:
        rgb = np.array(image.convert("RGB"), dtype=np.uint8)

    return save_pdf_page_asset_from_rgb(rgb, asset_dir, image_path.stem)


def save_pdf_page_asset_from_rgb(image_rgb: np.ndarray, asset_dir: Path, stem: str) -> Path:
    rgb = np.asarray(image_rgb, dtype=np.uint8)

    if not pdf_asset_should_use_color(rgb):
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        asset_path = asset_dir / f"{stem}.tif"
        Image.fromarray(bw).convert("1").save(
            asset_path,
            format="TIFF",
            compression="group4",
            dpi=(300, 300),
        )
        return asset_path

    asset_path = asset_dir / f"{stem}.jpg"
    Image.fromarray(rgb).save(
        asset_path,
        format="JPEG",
        quality=PDF_JPEG_QUALITY,
        optimize=True,
        progressive=True,
        subsampling=0,
        dpi=(300, 300),
    )
    return asset_path


def combine_images_to_pdf(image_paths: Sequence[Path], pdf_path: Path) -> Path:
    if not image_paths:
        raise ValueError("No images available for PDF generation.")

    try:
        import img2pdf
    except ImportError as exc:
        raise RuntimeError("Compact PDF generation requires the Python package 'img2pdf'.") from exc

    try:
        payloads = [path.read_bytes() for path in image_paths]
        pdf_bytes = img2pdf.convert(*payloads)
        if pdf_bytes is None:
            raise RuntimeError("img2pdf returned no PDF payload.")
        pdf_path.write_bytes(pdf_bytes)
        return pdf_path
    except Exception:
        # Fall back to re-encoded temporary assets only when direct embedding is
        # not supported for a given input format.
        pass

    from tempfile import TemporaryDirectory

    with TemporaryDirectory() as temp_dir:
        asset_dir = Path(temp_dir)
        asset_paths = [save_pdf_page_asset(image_path, asset_dir) for image_path in image_paths]
        pdf_bytes = img2pdf.convert([str(path) for path in asset_paths])
        if pdf_bytes is None:
            raise RuntimeError("img2pdf returned no PDF payload.")
        pdf_path.write_bytes(pdf_bytes)
    return pdf_path


def safe_unlink(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        return
    except PermissionError:
        # Windows Defender / Tesseract can keep a transient read handle alive a
        # little longer. Leaving one temp file behind is better than crashing.
        return
    except OSError:
        return


def cleanup_pipeline_outputs(
    output_paths: Sequence[Path],
    *,
    combined_pdf: Path | None = None,
    ocr_pdf: Path | None = None,
) -> Path | None:
    final_target = ocr_pdf or combined_pdf
    if final_target is None:
        return None

    for output_path in output_paths:
        safe_unlink(output_path)

    if ocr_pdf is not None and combined_pdf is not None and combined_pdf != ocr_pdf:
        safe_unlink(combined_pdf)

    return final_target


def safe_image_to_data(
    pytesseract: Any,
    image: np.ndarray | str | Path,
    *,
    lang: str,
    config: str = "",
) -> dict[str, list[Any]]:
    if isinstance(image, (str, Path)):
        return pytesseract.image_to_data(
            str(image),
            lang=lang,
            config=config,
            output_type=pytesseract.Output.DICT,
        )

    temp_path = Path(tempfile.gettempdir()) / f"scan_optimizer_ocr_{uuid4().hex}.png"
    Image.fromarray(np.asarray(image, dtype=np.uint8)).save(temp_path, format="PNG")
    try:
        return pytesseract.image_to_data(
            str(temp_path),
            lang=lang,
            config=config,
            output_type=pytesseract.Output.DICT,
        )
    finally:
        safe_unlink(temp_path)


def _ocr_worker_count(task_count: int) -> int:
    return min(OCR_MAX_WORKERS, parallel_worker_count(task_count))


def _ocr_page_job(image_path: str, ocr_lang: str, tesseract_cmd: str) -> dict[str, object]:
    import pytesseract

    pytesseract.pytesseract.tesseract_cmd = tesseract_cmd
    image_file = Path(image_path)
    with Image.open(image_file) as image:
        width_px, height_px = image.size
    data = safe_image_to_data(pytesseract, image_file, lang=ocr_lang)

    words: list[tuple[float, float, float, float, str]] = []
    for index, text in enumerate(data["text"]):
        text = text.strip()
        if not text:
            continue
        confidence = float(data["conf"][index]) if data["conf"][index] != "-1" else -1.0
        if confidence < 0.0:
            continue
        words.append((
            float(data["left"][index]),
            float(data["top"][index]),
            float(data["width"][index]),
            float(data["height"][index]),
            text,
        ))

    return {
        "width_px": width_px,
        "height_px": height_px,
        "words": words,
    }


def collect_ocr_page_payloads(
    image_paths: Sequence[Path],
    ocr_lang: str,
    tesseract_cmd: str,
    progress_callback: ProgressCallback | None = None,
) -> list[dict[str, object]]:
    if not image_paths:
        return []

    worker_count = _ocr_worker_count(len(image_paths))
    if worker_count <= 1:
        payloads: list[dict[str, object]] = []
        total = len(image_paths)
        for index, image_path in enumerate(image_paths):
            payloads.append(_ocr_page_job(str(image_path), ocr_lang, tesseract_cmd))
            emit_progress(progress_callback, (index + 1) / total, f"OCR: {image_path.name}")
        return payloads

    emit_progress(progress_callback, 0.0, f"Starting OCR parallel processing with {worker_count} workers...")
    payloads: list[dict[str, object] | None] = [None] * len(image_paths)
    with ProcessPoolExecutor(max_workers=worker_count) as executor:
        future_to_index = {
            executor.submit(_ocr_page_job, str(image_path), ocr_lang, tesseract_cmd): index
            for index, image_path in enumerate(image_paths)
        }
        completed = 0
        for future in as_completed(future_to_index):
            index = future_to_index[future]
            payloads[index] = future.result()
            completed += 1
            emit_progress(progress_callback, completed / len(image_paths), f"OCR: {image_paths[index].name}")

    completed_payloads: list[dict[str, object]] = []
    for payload in payloads:
        if payload is not None:
            completed_payloads.append(payload)
    return completed_payloads


def combine_images_to_ocr_pdf(
    image_paths: Sequence[Path],
    pdf_path: Path,
    ocr_lang: str,
    base_pdf_path: Path | None = None,
    progress_callback: ProgressCallback | None = None,
) -> Path:
    if not image_paths:
        raise ValueError("No images available for OCR PDF generation.")

    tesseract_cmd = find_tesseract_cmd()
    if tesseract_cmd is None:
        raise RuntimeError(
            "Tesseract OCR was not found on PATH. Install Tesseract and try again."
        )

    try:
        import pytesseract
        from pypdf import PdfReader, PdfWriter
        from reportlab.pdfgen import canvas
    except ImportError as exc:
        raise RuntimeError(
            "OCR PDF support requires the Python packages 'pytesseract', 'pypdf' and 'reportlab'."
        ) from exc

    pytesseract.pytesseract.tesseract_cmd = tesseract_cmd

    temp_base_pdf = None
    if base_pdf_path is None:
        temp_base_pdf = pdf_path.with_name(f"{pdf_path.stem}_base.pdf")
        base_pdf_path = combine_images_to_pdf(image_paths, temp_base_pdf)

    ocr_payloads = collect_ocr_page_payloads(image_paths, ocr_lang, tesseract_cmd, progress_callback=progress_callback)

    reader = PdfReader(str(base_pdf_path))
    writer = PdfWriter()

    for page, image_path, page_payload in zip(reader.pages, image_paths, ocr_payloads):
        page_width = float(page.mediabox.width)
        page_height = float(page.mediabox.height)

        width_px = int(page_payload["width_px"])
        height_px = int(page_payload["height_px"])
        words = page_payload["words"]

        packet = io.BytesIO()
        overlay_canvas = canvas.Canvas(packet, pagesize=(page_width, page_height), pageCompression=1)
        scale_x = page_width / max(width_px, 1)
        scale_y = page_height / max(height_px, 1)

        for left, top, _width, height, text in words:
            x = left * scale_x
            y = page_height - (top + height) * scale_y
            font_size = max(6.0, height * scale_y * 0.9)

            text_object = overlay_canvas.beginText()
            text_object.setTextRenderMode(3)
            text_object.setTextOrigin(x, y)
            text_object.setFont("Helvetica", font_size)
            text_object.textOut(text)
            overlay_canvas.drawText(text_object)

        overlay_canvas.showPage()
        overlay_canvas.save()
        packet.seek(0)

        overlay_reader = PdfReader(packet)
        page.merge_page(overlay_reader.pages[0])
        writer.add_page(page)

    with pdf_path.open("wb") as handle:
        writer.write(handle)

    if temp_base_pdf is not None and temp_base_pdf.exists():
        temp_base_pdf.unlink()
    return pdf_path


def process_file(
    source_path: Path,
    args: argparse.Namespace,
    params: PipelineParams,
    progress_callback: ProgressCallback | None = None,
) -> dict[str, object]:
    emit_progress(progress_callback, 0.02, f"Lade {source_path.name}...")
    original = load_image(source_path)
    if args.format == "auto":
        if args.max_size > 0:
            print("  [notice] --max-size is ignored in PNG auto mode; fixed PNG presets are used.")
        emit_progress(progress_callback, 0.15, f"Optimiere {source_path.name}...")
        codec_result, optimized, preserve_mask = choose_fixed_png_codec(original, args.longest_side, params)
    else:
        emit_progress(progress_callback, 0.15, f"Optimiere {source_path.name}...")
        optimized, preserve_mask, _ = optimize_image(original, args.longest_side, params)
        emit_progress(progress_callback, 0.72, f"Kodiere {source_path.name}...")
        codec_result = choose_codec(optimized, preserve_mask, args.format)
    emit_progress(progress_callback, 0.9, f"Speichere {source_path.name}...")
    output_path = build_output_path(source_path, args.output_dir, codec_result.extension, args.output_suffix)
    output_path.write_bytes(codec_result.payload)
    original_size = source_path.stat().st_size
    reduction = 100.0 * (1.0 - (codec_result.size_bytes / max(original_size, 1)))

    emit_progress(progress_callback, 1.0, f"Fertig: {source_path.name}")
    return {
        "source": str(source_path),
        "output": str(output_path),
        "original_size": original_size,
        "optimized_size": codec_result.size_bytes,
        "reduction_percent": reduction,
        "codec": codec_result.name,
        "codec_full_ssim": codec_result.full_ssim,
        "codec_preserve_ssim": codec_result.preserve_ssim,
    }


def _process_file_job(source_path: str, args: argparse.Namespace, params: PipelineParams) -> dict[str, object]:
    try:
        cv2.setNumThreads(1)
    except Exception:
        pass
    return process_file(Path(source_path), args, params)


def process_files_batch(
    image_paths: Sequence[Path],
    args: argparse.Namespace,
    params: PipelineParams,
    progress_callback: ProgressCallback | None = None,
) -> list[dict[str, object]]:
    if not image_paths:
        return []

    worker_count = parallel_worker_count(len(image_paths))
    if worker_count <= 1:
        sequential_summaries: list[dict[str, object]] = []
        total = len(image_paths)
        for index, image_path in enumerate(image_paths):
            def per_file_progress(fraction: float, message: str, *, task_index: int = index) -> None:
                emit_progress(progress_callback, (task_index + max(0.0, min(1.0, fraction))) / total, message)

            sequential_summaries.append(process_file(image_path, args, params, progress_callback=per_file_progress))
        return sequential_summaries

    emit_progress(progress_callback, 0.0, f"Starte Parallelverarbeitung mit {worker_count} Prozessen...")
    summaries: list[dict[str, object] | None] = [None] * len(image_paths)
    try:
        with ProcessPoolExecutor(max_workers=worker_count) as executor:
            future_to_index = {
                executor.submit(_process_file_job, str(image_path), args, params): index
                for index, image_path in enumerate(image_paths)
            }
            completed = 0
            for future in as_completed(future_to_index):
                index = future_to_index[future]
                summaries[index] = future.result()
                completed += 1
                emit_progress(progress_callback, completed / len(image_paths), f"Fertig: {image_paths[index].name}")
    except Exception:
        fallback_summaries: list[dict[str, object]] = []
        total = len(image_paths)
        for index, image_path in enumerate(image_paths):
            def per_file_progress(fraction: float, message: str, *, task_index: int = index) -> None:
                emit_progress(progress_callback, (task_index + max(0.0, min(1.0, fraction))) / total, message)

            fallback_summaries.append(process_file(image_path, args, params, progress_callback=per_file_progress))
        return fallback_summaries

    completed_summaries: list[dict[str, object]] = []
    for summary in summaries:
        if summary is not None:
            completed_summaries.append(summary)
    return completed_summaries


def print_benchmark_report(resolution_results: list[dict[str, float]], pipeline_results: list[BenchmarkResult]) -> None:
    print("Resolution benchmark:")
    for item in resolution_results:
        print(
            f"  longest_side={int(item['longest_side'])} preserve_ssim={item['preserve_ssim']:.5f} preserve_mae={item['preserve_mae']:.3f}"
        )
    print("\nTop pipeline candidates:")
    for rank, result in enumerate(pipeline_results[:5], start=1):
        print(
            f"  #{rank} score={result.score:.2f} longest_side={result.longest_side} preserve_ssim={result.preserve_ssim:.5f} "
            f"preserve_mae={result.preserve_mae:.3f} bg_mean={result.background_mean:.2f} white_fraction={result.white_fraction:.3f} "
            f"row_p95={result.row_deviation_p95:.3f} params={json.dumps(asdict(result.params), sort_keys=True)}"
        )


def main() -> int:
    multiprocessing.freeze_support()
    args = parse_args()
    if not args.inputs:
        print("No input files provided.")
        return 1

    if args.ocr_pdf and find_tesseract_cmd() is None:
        print("OCR PDF requested, but Tesseract OCR was not found on PATH.")
        print("Install Tesseract and try again, or disable the OCR option.")
        return 2

    images = list_input_images(args.inputs, args.recursive)
    if not images:
        print("No supported image files found.")
        return 1

    default_params = PipelineParams()

    if args.benchmark:
        benchmark_payload: dict[str, object] = {}
        for image_path in images:
            image = load_image(image_path)
            resolution_results = benchmark_resolutions(image, default_params)
            recommended_side = recommend_longest_side(image, default_params)
            pipeline_results = benchmark_pipeline(image, recommended_side)
            print(f"\nBenchmark for {image_path}:")
            print_benchmark_report(resolution_results, pipeline_results)
            benchmark_payload[str(image_path)] = {
                "resolution_results": resolution_results,
                "recommended_longest_side": recommended_side,
                "top_pipeline_results": [
                    {
                        **asdict(result),
                        "params": asdict(result.params),
                    }
                    for result in pipeline_results[:10]
                ],
            }
        if args.benchmark_json:
            args.benchmark_json.write_text(json.dumps(benchmark_payload, indent=2), encoding="utf-8")
        return 0

    params = replace(default_params, white_threshold=args.white_threshold)
    summaries = process_files_batch(images, args, params)
    for summary in summaries:
        print(
            f"Optimized {summary['source']} -> {summary['output']} | {summary['codec']} | "
            f"{summary['original_size'] / 1024:.1f} KiB -> {summary['optimized_size'] / 1024:.1f} KiB "
            f"({summary['reduction_percent']:.1f}% smaller)"
        )

    output_paths = [Path(str(summary["output"])) for summary in summaries]
    if output_paths and (args.combine_pdf or args.ocr_pdf):
        combined_pdf = build_combined_pdf_path(output_paths, ocr=False)
        combine_images_to_pdf(output_paths, combined_pdf)
        print(f"Combined PDF written to {combined_pdf}")

        final_target: Path | None = combined_pdf
        if args.ocr_pdf:
            ocr_pdf = build_combined_pdf_path(output_paths, ocr=True)
            combine_images_to_ocr_pdf(output_paths, ocr_pdf, args.ocr_lang, base_pdf_path=combined_pdf)
            print(f"OCR PDF written to {ocr_pdf}")
            final_target = cleanup_pipeline_outputs(output_paths, combined_pdf=combined_pdf, ocr_pdf=ocr_pdf)
        else:
            final_target = cleanup_pipeline_outputs(output_paths, combined_pdf=combined_pdf)

        if final_target is not None:
            print(f"Kept final output only: {final_target}")

    return 0 if summaries else 1


if __name__ == "__main__":
    raise SystemExit(main())