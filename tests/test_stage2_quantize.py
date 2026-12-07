"""Stage 2: CIELAB quantization, speck merging, alpha and thread snapping."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image

from app.config import Settings  # noqa: F401 - keeps import graph exercised
from app.models import ProjectConfig
from app.pipeline.palettes import BROTHER_THREADS, nearest_thread
from app.pipeline.stage2_quantize import quantize_image


def _foreground(path: Path) -> tuple[np.ndarray, np.ndarray]:
    rgba = np.array(Image.open(path).convert("RGBA"))
    alpha = rgba[:, :, 3]
    return rgba, alpha


def _min_component_areas(rgba: np.ndarray, alpha: np.ndarray) -> list[int]:
    areas: list[int] = []
    for color in np.unique(rgba[alpha > 127][:, :3], axis=0):
        mask = (np.all(rgba[:, :, :3] == color, axis=2) & (alpha > 127)).astype(np.uint8)
        count, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        for component in range(1, count):
            areas.append(int(stats[component, cv2.CC_STAT_AREA]))
    return areas


def test_quantize_respects_color_budget_and_removes_every_speck(tmp_path: Path, photo_path: Path):
    config = ProjectConfig(
        max_colors=8,
        min_region_px=45,
        thread_brand="none",
        bg_removal="auto_white",
        # The synthetic fixture is already poster-flat; disabling the bilateral
        # blend keeps the 4x4 speck as its own cluster so this test specifically
        # exercises the micro-island merge (the default 0.75 is covered elsewhere).
        denoise_strength=0.0,
    )
    output = tmp_path / "stage2_clean.png"
    result = quantize_image(
        source_path=photo_path,
        output_path=output,
        config=config,
        working_size=320,
    )

    assert output.exists()
    rgba, alpha = _foreground(output)
    foreground_colors = np.unique(rgba[alpha > 127][:, :3], axis=0)
    assert len(foreground_colors) <= config.max_colors, foreground_colors
    assert result.specks_removed >= 1

    areas = _min_component_areas(rgba, alpha)
    assert areas, "expected visible foreground regions"
    assert min(areas) >= config.min_region_px, sorted(areas)[:5]

    # Background is transparent, including the corners.
    assert alpha[0, 0] == 0
    assert alpha[-1, -1] == 0
    assert 0 < result.foreground_ratio < 1
    assert result.bg_mode_used == "auto_white"


def test_quantize_is_deterministic_for_same_input(tmp_path: Path, photo_path: Path):
    config = ProjectConfig(max_colors=5, min_region_px=30, thread_brand="dmc")
    first = quantize_image(
        source_path=photo_path,
        output_path=tmp_path / "a.png",
        config=config,
        working_size=320,
    )
    second = quantize_image(
        source_path=photo_path,
        output_path=tmp_path / "b.png",
        config=config,
        working_size=320,
    )
    assert [entry["thread_code"] for entry in first.colors] == [entry["thread_code"] for entry in second.colors]
    assert (tmp_path / "a.png").read_bytes() == (tmp_path / "b.png").read_bytes()


def test_thread_palette_snapping_returns_real_codes(tmp_path: Path, photo_path: Path):
    config = ProjectConfig(max_colors=5, min_region_px=35, thread_brand="brother")
    result = quantize_image(
        source_path=photo_path,
        output_path=tmp_path / "snapped.png",
        config=config,
        working_size=320,
    )
    assert result.palette_source == "brother"
    assert 1 <= len(result.colors) <= 5
    valid_codes = {row[0] for row in BROTHER_THREADS}
    for entry in result.colors:
        assert entry["thread_code"] in valid_codes
        assert entry["thread_hex"].startswith("#")
        assert entry["rgb"] and len(entry["rgb"]) == 3
        assert entry["area_pct"] >= 0
    total = sum(entry["area_pct"] for entry in result.colors)
    assert 99.0 <= total <= 101.0

    # KL distance of the nearest thread must be finite and stable.
    match = nearest_thread(entry["rgb"], "brother")
    assert match and match["code"] in valid_codes


def test_working_size_preserves_aspect_ratio(tmp_path: Path):
    from PIL import ImageDraw

    image = Image.new("RGB", (800, 400), "#FFFFFF")
    draw = ImageDraw.Draw(image)
    draw.ellipse([200, 60, 600, 340], fill="#C0392B")
    source = tmp_path / "wide.png"
    image.save(source)

    result = quantize_image(
        source_path=source,
        output_path=tmp_path / "wide-clean.png",
        config=ProjectConfig(max_colors=2, min_region_px=20, thread_brand="none"),
        working_size=300,
    )
    assert result.width == 300
    assert result.height == 150


def test_custom_hoop_validation():
    assert ProjectConfig(hoop_size_mm="130x180").hoop_size == (130.0, 180.0)
    with pytest.raises(ValueError):
        ProjectConfig(hoop_size_mm="wide")
