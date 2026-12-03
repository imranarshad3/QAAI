"""Visual comparison: pixel diff, diff image, side-by-side and overlay.

VISUAL_REGRESSION.md. An approved baseline is never overwritten here; this
module only produces comparison artifacts and a score. Promotion is a separate,
human-approved API action.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageChops, ImageDraw

# Per-channel difference below this is treated as encoding noise, not a change.
CHANNEL_TOLERANCE = 12


@dataclass(slots=True)
class ComparisonResult:
    diff_percentage: float
    diff_pixels: int
    total_pixels: int
    width: int
    height: int
    size_mismatch: bool
    affected_regions: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _load_rgb(path: Path) -> Image.Image:
    img = Image.open(path)
    img.load()
    return img.convert("RGB")


def _apply_masks(img: Image.Image, regions: list[dict[str, Any]]) -> Image.Image:
    """Paint masked regions a flat colour so dynamic content cannot register."""
    if not regions:
        return img
    out = img.copy()
    draw = ImageDraw.Draw(out)
    for r in regions:
        try:
            x, y = int(r["x"]), int(r["y"])
            w, h = int(r["width"]), int(r["height"])
        except (KeyError, TypeError, ValueError):
            continue
        if w <= 0 or h <= 0:
            continue
        draw.rectangle([x, y, x + w, y + h], fill=(0, 0, 0))
    return out


def _bounding_boxes(mask: np.ndarray, *, max_boxes: int = 20,
                    min_area: int = 64) -> list[dict[str, Any]]:
    """Cluster changed pixels into coarse boxes by scanning changed rows.

    shortcut: row-band clustering, not true connected components; upgrade to
    scipy.ndimage.label if per-component precision is ever needed.
    """
    rows = np.where(mask.any(axis=1))[0]
    if rows.size == 0:
        return []

    boxes: list[dict[str, Any]] = []
    start = int(rows[0])
    prev = int(rows[0])
    for r in rows[1:]:
        r = int(r)
        # A gap of >4 blank rows starts a new band.
        if r - prev > 4:
            boxes.append((start, prev))
            start = r
        prev = r
    boxes.append((start, prev))

    out: list[dict[str, Any]] = []
    for y0, y1 in boxes[:max_boxes]:
        band = mask[y0 : y1 + 1]
        cols = np.where(band.any(axis=0))[0]
        if cols.size == 0:
            continue
        x0, x1 = int(cols[0]), int(cols[-1])
        w, h = x1 - x0 + 1, y1 - y0 + 1
        if w * h < min_area:
            continue
        out.append({
            "x": x0, "y": int(y0), "width": w, "height": h,
            "changed_pixels": int(band[:, x0 : x1 + 1].sum()),
        })
    return out


def compare_images(
    baseline_path: Path,
    current_path: Path,
    *,
    masked_regions: list[dict[str, Any]] | None = None,
    output_dir: Path | None = None,
    artifact_stem: str = "visual",
) -> tuple[ComparisonResult, dict[str, Path]]:
    """Compare two screenshots. Returns the result and any artifact paths written."""
    notes: list[str] = []
    base = _load_rgb(baseline_path)
    curr = _load_rgb(current_path)

    size_mismatch = base.size != curr.size
    if size_mismatch:
        notes.append(
            f"Image sizes differ (baseline {base.size[0]}x{base.size[1]}, "
            f"current {curr.size[0]}x{curr.size[1]}). Compared on the overlapping area; "
            "a size change is itself usually a meaningful difference."
        )

    # Compare on the common area so a taller page still yields a usable diff.
    width = min(base.size[0], curr.size[0])
    height = min(base.size[1], curr.size[1])
    if width == 0 or height == 0:
        return (
            ComparisonResult(100.0, 0, 0, 0, 0, True,
                             notes=notes + ["Images have no overlapping area."]),
            {},
        )

    base_c = base.crop((0, 0, width, height))
    curr_c = curr.crop((0, 0, width, height))

    masks = masked_regions or []
    base_m = _apply_masks(base_c, masks)
    curr_m = _apply_masks(curr_c, masks)

    base_a = np.asarray(base_m, dtype=np.int16)
    curr_a = np.asarray(curr_m, dtype=np.int16)
    delta = np.abs(base_a - curr_a)
    changed = (delta.max(axis=2) > CHANNEL_TOLERANCE)

    diff_pixels = int(changed.sum())
    total_pixels = width * height
    # Masked area is excluded from the denominator, so a big mask cannot
    # dilute a real difference into looking small.
    masked_area = 0
    for r in masks:
        try:
            masked_area += max(0, int(r["width"])) * max(0, int(r["height"]))
        except (KeyError, TypeError, ValueError):
            continue
    comparable = max(1, total_pixels - min(masked_area, total_pixels - 1))
    diff_percentage = round(100.0 * diff_pixels / comparable, 4)

    if size_mismatch:
        # Area present in only one image counts as changed.
        extra = (max(base.size[0], curr.size[0]) * max(base.size[1], curr.size[1])) - total_pixels
        if extra > 0:
            diff_pixels += extra
            diff_percentage = round(
                min(100.0, 100.0 * diff_pixels / max(1, comparable + extra)), 4
            )

    result = ComparisonResult(
        diff_percentage=diff_percentage,
        diff_pixels=diff_pixels,
        total_pixels=total_pixels,
        width=width,
        height=height,
        size_mismatch=size_mismatch,
        affected_regions=_bounding_boxes(changed),
        notes=notes,
    )

    artifacts: dict[str, Path] = {}
    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
        artifacts["diff"] = _write_diff(base_c, curr_c, changed, output_dir, artifact_stem)
        artifacts["side_by_side"] = _write_side_by_side(base, curr, output_dir, artifact_stem)
        artifacts["overlay"] = _write_overlay(base_c, curr_c, output_dir, artifact_stem)
    return result, artifacts


def _write_diff(base: Image.Image, curr: Image.Image, changed: np.ndarray,
                out: Path, stem: str) -> Path:
    """Greyed current image with changed pixels highlighted in magenta."""
    grey = curr.convert("L").convert("RGB")
    faded = Image.blend(grey, Image.new("RGB", grey.size, (255, 255, 255)), 0.55)
    arr = np.asarray(faded).copy()
    arr[changed] = (255, 0, 170)
    img = Image.fromarray(arr, mode="RGB")

    draw = ImageDraw.Draw(img)
    for box in _bounding_boxes(changed):
        draw.rectangle(
            [box["x"], box["y"], box["x"] + box["width"], box["y"] + box["height"]],
            outline=(230, 0, 140), width=2,
        )
    path = out / f"{stem}-diff.png"
    img.save(path, "PNG", optimize=True)
    return path


def _write_side_by_side(base: Image.Image, curr: Image.Image, out: Path, stem: str) -> Path:
    gap = 16
    height = max(base.size[1], curr.size[1])
    width = base.size[0] + curr.size[0] + gap
    canvas = Image.new("RGB", (width, height), (24, 26, 33))
    canvas.paste(base, (0, 0))
    canvas.paste(curr, (base.size[0] + gap, 0))
    path = out / f"{stem}-side-by-side.png"
    canvas.save(path, "PNG", optimize=True)
    return path


def _write_overlay(base: Image.Image, curr: Image.Image, out: Path, stem: str) -> Path:
    """Difference-blend overlay: unchanged areas go black, changes glow."""
    overlay = ImageChops.difference(base, curr)
    boosted = overlay.point(lambda v: min(255, v * 4))
    path = out / f"{stem}-overlay.png"
    boosted.save(path, "PNG", optimize=True)
    return path


def classify(diff_percentage: float, threshold: float, *, size_mismatch: bool = False) -> str:
    """Map a score onto a VisualResult value. A score is a signal, not a verdict."""
    from app.enums import VisualResult

    if size_mismatch:
        return VisualResult.review_required
    if diff_percentage <= 0.0:
        return VisualResult.match
    if diff_percentage <= threshold:
        return VisualResult.match
    # Just over the line is worth a human look rather than an automatic failure.
    if diff_percentage <= threshold * 3:
        return VisualResult.review_required
    return VisualResult.difference_detected
