"""Visual diff tests using generated images."""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from app.browser.visual import classify, compare_images
from app.enums import VisualResult


def make(path: Path, size=(200, 120), bg=(255, 255, 255), rect=None) -> Path:
    img = Image.new("RGB", size, bg)
    if rect:
        ImageDraw.Draw(img).rectangle(rect[0], fill=rect[1])
    img.save(path, "PNG")
    return path


@pytest.fixture
def tmp(tmp_path) -> Path:
    return tmp_path


def test_identical_images_report_zero_difference(tmp):
    a = make(tmp / "a.png")
    b = make(tmp / "b.png")
    result, _ = compare_images(a, b)
    assert result.diff_pixels == 0
    assert result.diff_percentage == 0.0
    assert classify(result.diff_percentage, 0.1) == VisualResult.match


def test_changed_region_is_detected_and_located(tmp):
    a = make(tmp / "a.png")
    b = make(tmp / "b.png", rect=((((40, 30), (90, 70))), (255, 0, 0)))
    result, _ = compare_images(a, b)
    assert result.diff_pixels > 0
    assert result.affected_regions, "a changed block should produce a region"
    box = result.affected_regions[0]
    # The region should overlap where we actually drew.
    assert box["x"] <= 45 and box["y"] <= 35
    assert box["width"] >= 40 and box["height"] >= 30


def test_masked_region_is_ignored(tmp):
    a = make(tmp / "a.png")
    b = make(tmp / "b.png", rect=((((40, 30), (90, 70))), (255, 0, 0)))
    masked = [{"x": 35, "y": 25, "width": 60, "height": 50}]
    result, _ = compare_images(a, b, masked_regions=masked)
    assert result.diff_pixels == 0, "change inside a mask must not register"


def test_artifacts_are_written(tmp):
    a = make(tmp / "a.png")
    b = make(tmp / "b.png", rect=((((10, 10), (50, 50))), (0, 0, 255)))
    out = tmp / "artifacts"
    result, artifacts = compare_images(a, b, output_dir=out, artifact_stem="t")
    assert set(artifacts) == {"diff", "side_by_side", "overlay"}
    for p in artifacts.values():
        assert p.exists() and p.stat().st_size > 0
        assert Image.open(p).size[0] > 0
    assert result.diff_percentage > 0


def test_size_mismatch_forces_review(tmp):
    a = make(tmp / "a.png", size=(200, 120))
    b = make(tmp / "b.png", size=(200, 200))
    result, _ = compare_images(a, b)
    assert result.size_mismatch
    assert classify(result.diff_percentage, 0.1, size_mismatch=True) == VisualResult.review_required


def test_tiny_antialias_noise_stays_under_tolerance(tmp):
    a = make(tmp / "a.png", bg=(255, 255, 255))
    # 5/255 per channel is below CHANNEL_TOLERANCE.
    b = make(tmp / "b.png", bg=(250, 250, 250))
    result, _ = compare_images(a, b)
    assert result.diff_pixels == 0


def test_classification_bands():
    assert classify(0.05, 0.1) == VisualResult.match
    assert classify(0.2, 0.1) == VisualResult.review_required
    assert classify(5.0, 0.1) == VisualResult.difference_detected
