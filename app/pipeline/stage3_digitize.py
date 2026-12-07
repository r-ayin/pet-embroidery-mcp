"""Stage 3 - digitization, stitch preview and physical embroidery linting.

Primary engine: the ZigZag CLI, wrapped in an adapter that probes --help for the
flags actually supported and accepts a full command template via env. When the
binary is absent (CI, laptops, quick local demos) a deterministic pyembroidery
fallback sews the quantized colour blocks into a valid stitch file, so the API,
MCP tools and widget work end to end without ZigZag installed.
"""

from __future__ import annotations

import base64
import html
import json
import logging
import math
import os
import shlex
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

import cv2
import numpy as np
import pyembroidery as pe
from PIL import Image, ImageDraw

from app.models import LinterMetrics, LinterReport, LinterWarning, ProjectConfig

log = logging.getLogger(__name__)

SUPPORTED_FORMATS = ("pes", "dst", "jef", "vp3", "exp")
STITCH_STYLES = ("fill", "ripple", "contour", "meander", "cross_stitch", "centre_line")
OUTLINE_MODES = ("none", "single_run", "triple_run", "satin_border")


class DigitizeError(RuntimeError):
    pass


@dataclass
class DigitizeResult:
    stitch_paths: dict[str, Path]
    primary_format: str
    preview_path: Path
    worksheet_path: Path
    worksheet_json_path: Path
    linter: LinterReport
    engine: str
    thread_palette: list[dict[str, Any]] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)

    @property
    def primary_path(self) -> Path:
        return self.stitch_paths[self.primary_format]


# ---------------------------------------------------------------------------
# ZigZag CLI adapter
# ---------------------------------------------------------------------------
class ZigZagAdapter:
    """Thin, defensive wrapper around an external 'zigzag' binary.

    ZigZag builds differ in their flag names. The adapter probes '--help' once,
    maps StitchConfig values onto the flags that actually exist, and supports a
    complete override via ZIGZAG_CMD_TEMPLATE with {placeholders}.
    """

    FLAG_ALIASES: dict[str, tuple[str, ...]] = {
        "format": ("--format", "-f", "--output-format"),
        "width_mm": ("--width-mm", "--width", "-w"),
        "stitch_style": ("--stitch-style", "--style"),
        "outline_mode": ("--outline-mode", "--outline"),
        "pull_comp_mm": ("--pull-comp-mm", "--pull-compensation", "--pull-comp"),
        "underlay": ("--underlay",),
        "density_mm": ("--density-mm", "--density", "-d"),
        "fabric_preset": ("--fabric-preset", "--fabric"),
        "hoop_size_mm": ("--hoop", "--hoop-size"),
    }

    def __init__(self, settings: Any):
        self.settings = settings
        self.binary = (getattr(settings, "zigzag_bin", "") or "zigzag").strip() or "zigzag"
        self._probed = False
        self._available = False
        self._help = ""
        self._version = ""
        self._supported: set[str] = set()

    # -- probing ---------------------------------------------------------
    def probe(self) -> "ZigZagAdapter":
        if self._probed:
            return self
        self._probed = True
        if not shutil.which(self.binary) and not Path(self.binary).exists():
            log.info("zigzag binary %r not found; fallback digitizer will be used", self.binary)
            return self
        try:
            version = subprocess.run(
                [self.binary, "--version"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self._version = (version.stdout or version.stderr).strip().splitlines()[0] if (version.stdout or version.stderr).strip() else ""
        except Exception:  # noqa: BLE001
            self._version = ""
        try:
            helptext = subprocess.run(
                [self.binary, "--help"],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self._help = (helptext.stdout or "") + "\n" + (helptext.stderr or "")
        except Exception:  # noqa: BLE001
            self._help = ""
        self._available = True
        for key, aliases in self.FLAG_ALIASES.items():
            for alias in aliases:
                if alias in self._help:
                    self._supported.add(key)
                    break
        log.info(
            "zigzag detected (version=%r, mapped flags=%s)",
            self._version or "unknown",
            sorted(self._supported) or "none",
        )
        return self

    @property
    def available(self) -> bool:
        return self.probe()._available

    @property
    def version(self) -> str:
        return self.probe()._version

    # -- command building -------------------------------------------------
    def _value_flags(self, config: ProjectConfig, fmt: str) -> list[str]:
        values: dict[str, Any] = {
            "format": fmt,
            "width_mm": config.width_mm,
            "stitch_style": config.stitch_style,
            "outline_mode": config.outline_mode,
            "pull_comp_mm": config.pull_comp_mm,
            "underlay": config.underlay,
            "density_mm": config.density_mm,
            "fabric_preset": config.fabric_preset,
            "hoop_size_mm": config.hoop_size_mm,
        }
        args: list[str] = []
        for key, value in values.items():
            if key not in self._supported:
                continue
            flag = next(alias for alias in self.FLAG_ALIASES[key] if alias in self._help)
            args.extend([flag, str(value)])
        return args

    def build_command(self, input_path: Path, output_path: Path, config: ProjectConfig, fmt: str) -> list[str]:
        template = (getattr(self.settings, "zigzag_cmd_template", "") or "").strip()
        if template:
            command = template.format(
                bin=self.binary,
                input=str(input_path),
                output=str(output_path),
                format=fmt,
                width_mm=config.width_mm,
                stitch_style=config.stitch_style,
                outline_mode=config.outline_mode,
                pull_comp_mm=config.pull_comp_mm,
                underlay=config.underlay,
                density_mm=config.density_mm,
                fabric_preset=config.fabric_preset,
                hoop_size_mm=config.hoop_size_mm,
            )
            return shlex.split(command)

        args = [self.binary, "convert", str(input_path), "-o", str(output_path)]
        args.extend(self._value_flags(config, fmt))
        # ZigZag infers the format from the output extension when no --format flag
        # is advertised by its own --help output.
        return args

    # -- execution ---------------------------------------------------------
    def convert(self, clean_png: Path, output_path: Path, config: ProjectConfig, fmt: str) -> bool:
        if not self.available:
            return False
        command = self.build_command(clean_png, output_path, config, fmt)
        log.info("zigzag convert: %s", " ".join(command))
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=int(getattr(self.settings, "zigzag_timeout_s", 180) or 180),
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("zigzag invocation failed: %s", exc)
            return False
        if completed.returncode != 0:
            tail = ((completed.stderr or "") + "\n" + (completed.stdout or "")).strip().splitlines()[-5:]
            log.warning("zigzag exited %s: %s", completed.returncode, " | ".join(tail))
            return False
        if not output_path.exists() or output_path.stat().st_size < 32:
            log.warning("zigzag reported success but produced no usable file at %s", output_path)
            return False
        return True


# ---------------------------------------------------------------------------
# Fallback digitizer
# ---------------------------------------------------------------------------
def _read_rgba(path: Path) -> np.ndarray:
    data = np.array(Image.open(path).convert("RGBA"))
    return data


def _fitted_design_size(clean_png: Path, config: ProjectConfig) -> tuple[float, float, float]:
    """Return a width that preserves aspect ratio and fits 92% of the hoop.

    The user-facing width_mm is the desired artwork width. When auto_fit is on,
    portrait/landscape inputs that would overflow the hoop are scaled down before
    digitizing, instead of generating an oversized design and only warning later.
    """

    rgba = _read_rgba(clean_png)
    alpha = rgba[:, :, 3]
    ys, xs = np.where(alpha > 127)
    if len(xs) == 0:
        source_h, source_w = rgba.shape[:2]
        aspect = max(0.05, float(source_w) / max(1.0, float(source_h)))
    else:
        bbox_w = max(1, int(xs.max()) - int(xs.min()) + 1)
        bbox_h = max(1, int(ys.max()) - int(ys.min()) + 1)
        aspect = float(bbox_w) / float(bbox_h)

    requested = float(config.width_mm)
    width = requested
    if config.auto_fit:
        hoop_w, hoop_h = config.hoop_size
        max_w = hoop_w * 0.92
        max_h = hoop_h * 0.92
        width = min(width, max_w)
        height = width / aspect
        if height > max_h:
            width *= max_h / height
        width = max(20.0, round(width, 2))
    return width, round(width / aspect, 2), round(aspect, 4)


def _palette_rgb(entry: dict[str, Any]) -> tuple[int, int, int]:
    rgb = entry.get("rgb") or (40, 40, 40)
    return int(rgb[0]), int(rgb[1]), int(rgb[2])


def _contour_paths(
    component: np.ndarray,
    *,
    mm_per_px: float,
    passes: int,
    spacing_px: int,
) -> list[list[tuple[int, int]]]:
    contours, _ = cv2.findContours(component.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not contours:
        return []
    contour = max(contours, key=cv2.contourArea)
    if len(contour) < 3:
        return []
    epsilon = max(1.0, 0.35 / max(mm_per_px, 1e-6))
    approx = cv2.approxPolyDP(contour, epsilon, True).reshape(-1, 2)
    if len(approx) < 3:
        approx = contour.reshape(-1, 2)
    point_step = max(1, int(round(1.1 / max(mm_per_px, 1e-6))))
    sampled = approx[::point_step]
    if len(sampled) < 3:
        sampled = approx
    closed = [tuple(int(v) for v in point) for point in sampled]
    closed.append(closed[0])
    paths = [closed]
    # Additional parallel passes make a thicker, satin-like border.
    for index in range(1, max(1, passes)):
        offset = max(1, int(round(index * min(spacing_px, 3))))
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * offset + 1, 2 * offset + 1))
        variant = cv2.dilate(component.astype(np.uint8), kernel) if index % 2 == 1 else cv2.erode(component.astype(np.uint8), kernel)
        variant_contours, _ = cv2.findContours(variant, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        if not variant_contours:
            continue
        variant_contour = max(variant_contours, key=cv2.contourArea).reshape(-1, 2)
        variant_contour = variant_contour[::point_step]
        if len(variant_contour) < 3:
            continue
        loop = [tuple(int(v) for v in point) for point in variant_contour]
        loop.append(loop[0])
        paths.append(loop)
    return paths


def _scanline_paths(
    component: np.ndarray,
    *,
    spacing_px: int,
    step_px: int,
) -> list[list[tuple[int, int]]]:
    ys, xs = np.where(component > 0)
    if len(ys) == 0:
        return []
    y0, y1 = int(ys.min()), int(ys.max())
    x0, x1 = int(xs.min()), int(xs.max())
    paths: list[list[tuple[int, int]]] = []
    row_index = 0
    for y in range(y0 + spacing_px // 2, y1 + 1, max(1, spacing_px)):
        row = component[y, x0 : x1 + 1]
        if not row.any():
            continue
        padded = np.concatenate(([0], row.astype(np.int8), [0]))
        diff = np.diff(padded)
        starts = np.where(diff == 1)[0]
        ends = np.where(diff == -1)[0] - 1
        runs = list(zip(starts, ends))
        if not runs:
            continue
        if row_index % 2 == 1:
            runs = list(reversed(runs))
        for start, end in runs:
            if end <= start:
                continue
            points = list(range(int(start) + x0, int(end) + x0 + 1, max(1, step_px)))
            if points[-1] != int(end) + x0:
                points.append(int(end) + x0)
            if row_index % 2 == 1:
                points.reverse()
            paths.append([(x, y) for x in points])
        row_index += 1
    return paths


def _build_fallback_pattern(clean_png: Path, config: ProjectConfig, palette: list[dict[str, Any]]) -> pe.EmbPattern:
    rgba = _read_rgba(clean_png)
    alpha = rgba[:, :, 3]
    foreground = alpha > 127
    ys, xs = np.where(foreground)
    if len(ys) == 0:
        raise DigitizeError("stage2 image has no opaque pixels")
    x0, x1 = int(xs.min()), int(xs.max())
    y0, y1 = int(ys.min()), int(ys.max())
    bbox_w = max(1, x1 - x0 + 1)
    bbox_h = max(1, y1 - y0 + 1)

    unit_per_px = (config.width_mm * 10.0) / bbox_w
    mm_per_px = config.width_mm / bbox_w
    foreground_area_px = float(foreground.sum())
    foreground_mm2 = foreground_area_px * mm_per_px * mm_per_px

    density_mm = max(0.2, config.density_mm)
    estimated = foreground_mm2 / max(0.05, density_mm * 2.2)
    if estimated > 26000:
        density_mm *= math.sqrt(estimated / 26000.0)
        log.info("fallback digitizer: density relaxed to %.2f mm to respect stitch budget", density_mm)
    spacing_px = max(2, int(round(density_mm / mm_per_px)))
    step_px = max(2, int(round(2.1 / mm_per_px)))

    pattern = pe.EmbPattern()
    processed_thread = False
    cursor: tuple[float, float] | None = None

    def to_units(point: tuple[int, int]) -> tuple[float, float]:
        x_px, y_px = point
        x = (x_px - x0) * unit_per_px + 10.0
        y = (y1 - y_px) * unit_per_px + 10.0
        return round(x, 1), round(y, 1)

    ordered = sorted(palette, key=lambda item: int(item.get("pixel_count", 0) or 0), reverse=True)
    for entry in ordered:
        if not entry.get("pixel_count", 0):
            continue
        rgb = _palette_rgb(entry)
        mask = foreground & np.all(rgba[:, :, :3] == np.array(rgb, dtype=np.uint8), axis=2)
        if not mask.any():
            continue
        count, components, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
        component_paths: list[list[tuple[int, int]]] = []
        for component_index in range(1, count):
            area = int(stats[component_index, cv2.CC_STAT_AREA])
            if area < max(8, config.min_region_px // 4):
                continue
            component = (components == component_index).astype(np.uint8)
            if config.underlay != "none" and (config.underlay != "auto" or area >= 300):
                # Edge underlay: one running-stitch pass along the shape before the fill.
                component_paths.extend(
                    _contour_paths(component, mm_per_px=mm_per_px, passes=1, spacing_px=spacing_px)
                )
            if config.outline_mode != "none" or config.stitch_style in ("contour", "ripple"):
                passes = {"single_run": 1, "triple_run": 3, "satin_border": 2, "none": 0}.get(config.outline_mode, 1)
                if config.stitch_style == "contour":
                    passes = max(1, passes)
                component_paths.extend(
                    _contour_paths(component, mm_per_px=mm_per_px, passes=passes, spacing_px=spacing_px)
                )
            if config.stitch_style in ("fill", "meander", "cross_stitch", "centre_line"):
                if config.stitch_style == "centre_line":
                    ys_c, xs_c = np.where(component > 0)
                    row = int(round(float(ys_c.mean())))
                    x_min, x_max = int(xs_c.min()), int(xs_c.max())
                    points = list(range(x_min, x_max + 1, max(2, step_px)))
                    if points and points[-1] != x_max:
                        points.append(x_max)
                    component_paths.append([(x, row) for x in points])
                else:
                    component_paths.extend(
                        _scanline_paths(component, spacing_px=spacing_px, step_px=step_px)
                    )
            elif config.stitch_style == "ripple":
                erode_step = max(1, spacing_px)
                kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * erode_step + 1, 2 * erode_step + 1))
                ripple = component.copy()
                for _ in range(6):
                    ripple = cv2.erode(ripple, kernel)
                    if not ripple.any():
                        break
                    ripple_paths = _contour_paths(ripple, mm_per_px=mm_per_px, passes=1, spacing_px=spacing_px)
                    if not ripple_paths:
                        break
                    component_paths.extend(ripple_paths)

        if not component_paths:
            continue
        pattern.add_thread(entry.get("thread_hex") or entry.get("cluster_hex") or "#333333")
        if processed_thread:
            pattern.color_change()
        processed_thread = True

        for path in component_paths:
            if len(path) < 2:
                continue
            start_units = to_units(path[0])
            if cursor is None:
                pattern.move_abs(*start_units)
            else:
                distance_mm = math.dist(cursor, start_units) / 10.0
                if distance_mm <= 2.5:
                    pattern.stitch_abs(*start_units)
                else:
                    pattern.move_abs(*start_units)
            for point in path[1:]:
                units = to_units(point)
                pattern.stitch_abs(*units)
            cursor = to_units(path[-1])

    pattern.end()
    if not processed_thread:
        raise DigitizeError("fallback digitizer produced no stitches from the quantized image")
    return pattern


def _write_formats(pattern: pe.EmbPattern, out_dir: Path, formats: Sequence[str]) -> dict[str, Path]:
    written: dict[str, Path] = {}
    for fmt in formats:
        fmt = fmt.lower()
        if fmt not in SUPPORTED_FORMATS:
            continue
        path = out_dir / f"design.{fmt}"
        pattern.write(str(path))
        if not path.exists() or path.stat().st_size < 32:
            raise DigitizeError(f"pyembroidery failed to write {fmt} at {path}")
        written[fmt] = path
    return written


def reformat_stitch_file(source: Path, target: Path) -> Path:
    """Convert an existing stitch file to another format without re-digitizing."""

    pattern = pe.read(str(source))
    if pattern is None:
        raise DigitizeError(f"cannot read stitch file {source}")
    target.parent.mkdir(parents=True, exist_ok=True)
    pattern.write(str(target))
    if not target.exists() or target.stat().st_size < 32:
        raise DigitizeError(f"cannot write stitch format {target.suffix}")
    return target


# ---------------------------------------------------------------------------
# Preview rendering
# ---------------------------------------------------------------------------
def _linen_background(width: int, height: int) -> Image.Image:
    rng = np.random.default_rng(4242)
    base = np.zeros((height, width, 3), dtype=np.float32)
    base[:, :] = (238, 230, 214)
    noise = rng.normal(0, 3.2, size=(height, width, 1))
    base += noise
    image = Image.fromarray(np.clip(base, 0, 255).astype(np.uint8), mode="RGB")
    draw = ImageDraw.Draw(image)
    for offset in range(-height, width, 7):
        draw.line([(offset, 0), (offset + height, height)], fill=(228, 219, 201), width=1)
    for offset in range(-height, width, 11):
        draw.line([(offset, 0), (offset + height, height)], fill=(245, 238, 224), width=1)
    return image


def render_stitch_preview(
    stitch_path: Path,
    output_path: Path,
    palette: list[dict[str, Any]],
    *,
    canvas: int = 1100,
    margin: int = 64,
) -> Path:
    pattern = pe.read(str(stitch_path))
    if pattern is None:
        raise DigitizeError(f"cannot read stitch file {stitch_path}")
    stitches = list(pattern.stitches)
    bounds = pattern.bounds()
    if not bounds or bounds[0] is None:
        raise DigitizeError("stitch file has no bounds")
    min_x, min_y, max_x, max_y = [float(v) for v in bounds]
    width = max(1.0, max_x - min_x)
    height = max(1.0, max_y - min_y)
    scale = (canvas - 2 * margin) / max(width, height)

    image = _linen_background(canvas, canvas)
    draw = ImageDraw.Draw(image, "RGBA")

    def to_px(x: float, y: float) -> tuple[float, float]:
        return (
            margin + (x - min_x) * scale,
            canvas - margin - (y - min_y) * scale,
        )

    # Prefer the thread order actually written into the stitch file: the fallback
    # digitizer reorders palette entries by area, so using palette order here would
    # paint the preview with the wrong colour sequence.
    colors: list[str] = []
    for thread in pattern.threadlist:
        hex_value = getattr(thread, "hex_color", None)
        if callable(hex_value):
            try:
                hex_value = hex_value()
            except Exception:  # noqa: BLE001
                hex_value = None
        if hex_value:
            colors.append(str(hex_value))
    if not colors:
        colors = [entry.get("thread_hex") or entry.get("cluster_hex") or "#444444" for entry in palette]
    if not colors:
        colors = ["#444444"]

    color_index = 0
    previous: tuple[float, float] | None = None
    previous_was_stitch = False
    for stitch in stitches:
        x, y, command = float(stitch[0]), float(stitch[1]), int(stitch[2])
        point = to_px(x, y)
        if command == pe.STITCH:
            if previous is not None and previous_was_stitch:
                draw.line([previous, point], fill=(70, 58, 45, 110), width=4)
                draw.line([previous, point], fill=colors[color_index % len(colors)], width=2)
            previous = point
            previous_was_stitch = True
        elif command == pe.JUMP:
            if previous is not None:
                _dashed_line(draw, previous, point, fill=(176, 94, 58, 150), width=1)
            previous = point
            previous_was_stitch = False
        elif command == pe.COLOR_CHANGE:
            color_index += 1
            previous = point
            previous_was_stitch = False
        elif command == pe.TRIM:
            previous = point
            previous_was_stitch = False
        elif command == pe.END:
            break

    output_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(output_path, format="PNG", optimize=True)
    return output_path


def _dashed_line(draw: ImageDraw.ImageDraw, start: tuple[float, float], end: tuple[float, float], **kwargs: Any) -> None:
    total = math.dist(start, end)
    if total < 2:
        return
    dash, gap = 5.0, 4.0
    distance = 0.0
    while distance < total:
        ratio_start = distance / total
        ratio_end = min(1.0, (distance + dash) / total)
        sx = start[0] + (end[0] - start[0]) * ratio_start
        sy = start[1] + (end[1] - start[1]) * ratio_start
        ex = start[0] + (end[0] - start[0]) * ratio_end
        ey = start[1] + (end[1] - start[1]) * ratio_end
        draw.line([(sx, sy), (ex, ey)], **kwargs)
        distance += dash + gap


# ---------------------------------------------------------------------------
# Physical linter
# ---------------------------------------------------------------------------
def inspect_stitch_file(
    stitch_path: Path,
    *,
    config: ProjectConfig,
    engine: str,
) -> tuple[LinterReport, dict[str, Any]]:
    pattern = pe.read(str(stitch_path))
    if pattern is None:
        raise DigitizeError(f"cannot read {stitch_path} for linting")
    stitches = list(pattern.stitches)
    stitch_count = sum(1 for stitch in stitches if int(stitch[2]) == pe.STITCH)
    jump_count = sum(1 for stitch in stitches if int(stitch[2]) == pe.JUMP)
    color_changes = sum(1 for stitch in stitches if int(stitch[2]) == pe.COLOR_CHANGE)
    trim_count = sum(1 for stitch in stitches if int(stitch[2]) == pe.TRIM)
    bounds = pattern.bounds()
    if bounds and bounds[0] is not None:
        width_mm = round((float(bounds[2]) - float(bounds[0])) / 10.0, 2)
        height_mm = round((float(bounds[3]) - float(bounds[1])) / 10.0, 2)
    else:
        width_mm = height_mm = 0.0
    thread_colors = len(pattern.threadlist) or (color_changes + 1 if stitches else 0)
    estimated_minutes = round(stitch_count / 700.0 + color_changes * 0.8 + jump_count / 300.0, 1)

    hoop_w, hoop_h = config.hoop_size
    warnings: list[LinterWarning] = []
    if width_mm > hoop_w + 0.01 or height_mm > hoop_h + 0.01:
        warnings.append(
            LinterWarning(
                code="hoop_overflow",
                severity="error",
                message=(
                    f"设计尺寸 {width_mm} × {height_mm} mm，超过 {config.hoop_size_mm} mm 绣框。"
                ),
                suggestion="减小 width_mm、改选更大的 hoop_size_mm，或裁剪画面。",
            )
        )
    if stitch_count > 25000:
        warnings.append(
            LinterWarning(
                code="too_dense",
                severity="warning",
                message=f"{stitch_count} 针过于密集，容易断线或起皱。",
                suggestion="增大 density_mm、提高 min_region_px，或减少 max_colors。",
            )
        )
    if stitch_count < 300:
        warnings.append(
            LinterWarning(
                code="too_sparse",
                severity="warning",
                message=f"只有 {stitch_count} 针，设计可能显得没绣完。",
                suggestion="降低 density_mm，或检查抠背景是否把主体删掉了。",
            )
        )
    if color_changes > 8:
        warnings.append(
            LinterWarning(
                code="too_many_color_changes",
                severity="warning",
                message=f"{color_changes} 次换色，需要换 {color_changes} 次线。",
                suggestion="减少 max_colors（宠物布贴 6 色以内比较舒适）。",
            )
        )
    if jump_count > 30:
        warnings.append(
            LinterWarning(
                code="high_jump_count",
                severity="warning",
                message=f"{jump_count} 次跳针会增加剪线时间，也容易挂线。",
                suggestion="提高 min_region_px 合并小色块，或减少 max_colors。",
            )
        )
    if width_mm > 0 and abs(width_mm - config.width_mm) > max(3.0, config.width_mm * 0.12):
        warnings.append(
            LinterWarning(
                code="width_mismatch",
                severity="info",
                message=(
                    f"实际绣宽 {width_mm} mm，与请求的 {config.width_mm} mm 不一致"
                    "（画面有透明边距时属正常）。"
                ),
                suggestion="width_mm 指的是画面宽度；上机前请再核对最终尺寸。",
            )
        )

    metrics = LinterMetrics(
        stitch_count=stitch_count,
        color_changes=color_changes,
        jump_count=jump_count,
        width_mm=width_mm,
        height_mm=height_mm,
        estimated_minutes=estimated_minutes,
        thread_colors=thread_colors,
        engine=engine,
    )
    report = LinterReport(
        passed=not any(warning.severity in ("warning", "error") for warning in warnings),
        metrics=metrics,
        warnings=warnings,
        hoop_size_mm=config.hoop_size_mm,
    )
    stats = {
        "stitch_count": stitch_count,
        "jump_count": jump_count,
        "color_changes": color_changes,
        "trim_count": trim_count,
        "width_mm": width_mm,
        "height_mm": height_mm,
        "estimated_minutes": estimated_minutes,
        "thread_colors": thread_colors,
        "engine": engine,
        "commands": len(stitches),
    }
    return report, stats


# ---------------------------------------------------------------------------
# Worksheet
# ---------------------------------------------------------------------------
def write_worksheet(
    *,
    output_html: Path,
    output_json: Path,
    project_id: str,
    revision_id: str,
    config: ProjectConfig,
    palette: list[dict[str, Any]],
    linter: LinterReport,
    stats: dict[str, Any],
    preview_path: Path,
    file_names: list[str],
) -> tuple[Path, Path]:
    payload = {
        "project_id": project_id,
        "revision_id": revision_id,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "config": config.model_dump(),
        "threads": palette,
        "linter": linter.model_dump(),
        "stats": stats,
        "files": file_names,
    }
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    preview_b64 = base64.b64encode(preview_path.read_bytes()).decode("ascii") if preview_path.exists() else ""
    thread_rows = "".join(
        f"<tr><td>{index + 1}</td><td>{html.escape(str(item.get('thread_code') or '-'))}</td>"
        f"<td><span class='swatch' style='background:{html.escape(str(item.get('thread_hex') or '#999'))}'></span>"
        f"{html.escape(str(item.get('thread_hex') or ''))}</td>"
        f"<td>{item.get('area_pct', 0)}%</td></tr>"
        for index, item in enumerate(palette)
    )
    warning_html = "".join(
        f"<li class='{html.escape(warning.severity)}'><b>{html.escape(warning.code)}</b> - "
        f"{html.escape(warning.message)}<br><small>{html.escape(warning.suggestion)}</small></li>"
        for warning in linter.warnings
    ) or "<li class='ok'>没有质检警告，可以上机。</li>"
    metrics = linter.metrics
    fabric_zh = {"cotton": "棉布", "knit": "针织", "cap": "帽片", "fleece": "抓绒", "felt": "毛毡"}.get(
        config.fabric_preset, config.fabric_preset
    )
    files_html = "".join(f"<li>{html.escape(name)}</li>" for name in file_names)
    document = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>刺绣生产工单 - {html.escape(revision_id)}</title>
<style>
  :root {{ --ink:#2c261f; --muted:#7a6a58; --line:#d9cbb6; --paper:#fbf7ef; --accent:#a3542c; }}
  * {{ box-sizing: border-box; }}
  body {{ margin:0; background:#e9dfcf; color:var(--ink); font:14px/1.55 "Segoe UI", system-ui, sans-serif; }}
  main {{ max-width: 900px; margin: 24px auto; background: var(--paper); padding: 36px 44px; box-shadow: 0 12px 40px #0002; }}
  h1 {{ font-size: 24px; margin: 0 0 2px; letter-spacing: .02em; }}
  h2 {{ font-size: 15px; text-transform: uppercase; letter-spacing: .12em; color: var(--accent); margin: 26px 0 8px; }}
  .sub {{ color: var(--muted); margin-bottom: 18px; }}
  .grid {{ display:grid; grid-template-columns: 1.1fr .9fr; gap: 26px; align-items:start; }}
  img {{ width:100%; border:1px solid var(--line); border-radius:6px; background:#fff; }}
  table {{ width:100%; border-collapse: collapse; font-size:13px; }}
  th, td {{ text-align:left; padding:7px 6px; border-bottom:1px solid var(--line); }}
  th {{ color:var(--muted); font-weight:600; }}
  .swatch {{ display:inline-block; width:13px; height:13px; border-radius:50%; border:1px solid #0003; margin-right:6px; vertical-align:-2px; }}
  ul.warnings {{ list-style:none; padding:0; margin:0; }}
  ul.warnings li {{ padding:8px 10px; border-left:3px solid #b07d3a; background:#f6eddc; margin-bottom:6px; }}
  ul.warnings li.error {{ border-color:#a33; background:#f8e3e0; }}
  ul.warnings li.ok {{ border-color:#3d7a4a; background:#e8f2e8; }}
  .metric {{ display:inline-block; margin:0 18px 10px 0; }}
  .metric b {{ display:block; font-size:20px; }}
  .metric span {{ color:var(--muted); font-size:12px; text-transform:uppercase; letter-spacing:.08em; }}
  footer {{ margin-top:28px; color:var(--muted); font-size:12px; border-top:1px solid var(--line); padding-top:12px; }}
  @media print {{ body {{ background:#fff; }} main {{ box-shadow:none; margin:0; max-width:none; }} }}
</style></head>
<body><main>
  <h1>宠物刺绣生产工单</h1>
  <div class="sub">项目 {html.escape(project_id)} · 修订 {html.escape(revision_id)} · {html.escape(stats.get('engine', 'unknown'))} 引擎</div>
  <div class="grid">
    <div><img alt="针迹预览" src="data:image/png;base64,{preview_b64}"></div>
    <div>
      <h2>针迹指标</h2>
      <div class="metric"><b>{metrics.stitch_count}</b><span>针数</span></div>
      <div class="metric"><b>{metrics.color_changes}</b><span>换色次数</span></div>
      <div class="metric"><b>{metrics.jump_count}</b><span>跳针次数</span></div>
      <div class="metric"><b>{metrics.width_mm} × {metrics.height_mm}</b><span>毫米</span></div>
      <div class="metric"><b>{metrics.estimated_minutes}</b><span>预计分钟</span></div>
      <h2>文件</h2>
      <ul>{files_html}</ul>
      <h2>绣框</h2>
      <p>{html.escape(config.hoop_size_mm)} 毫米 · {html.escape(fabric_zh)} · 密度 {config.density_mm} 毫米</p>
    </div>
  </div>
  <h2>线色顺序</h2>
  <table><thead><tr><th>序号</th><th>色号</th><th>颜色</th><th>占比</th></tr></thead>
  <tbody>{thread_rows}</tbody></table>
  <h2>质检提示</h2>
  <ul class="warnings">{warning_html}</ul>
  <footer>由宠物照片转刺绣 MCP 生成。请把本工单当作上机检查表；正式绣制前先在边角料上试针。</footer>
</main></body></html>"""
    output_html.parent.mkdir(parents=True, exist_ok=True)
    output_html.write_text(document, encoding="utf-8")
    return output_html, output_json


# ---------------------------------------------------------------------------
# Orchestration entry point
# ---------------------------------------------------------------------------
def digitize(
    *,
    clean_png: Path,
    output_dir: Path,
    config: ProjectConfig,
    settings: Any,
    palette: list[dict[str, Any]],
    formats: Sequence[str] | None = None,
    project_id: str = "",
    revision_id: str = "",
    engine_preference: str | None = None,
) -> DigitizeResult:
    output_dir.mkdir(parents=True, exist_ok=True)
    requested_formats: list[str] = []
    for fmt in list(formats or [config.output_format]):
        fmt = fmt.lower()
        if fmt in SUPPORTED_FORMATS and fmt not in requested_formats:
            requested_formats.append(fmt)
    if not requested_formats:
        raise DigitizeError("no supported output format requested")

    fitted_width, fitted_height, aspect_ratio = _fitted_design_size(clean_png, config)
    digit_config = config.model_copy(update={"width_mm": fitted_width})

    adapter = ZigZagAdapter(settings)
    engine = engine_preference or ("zigzag" if adapter.available else "fallback-pyembroidery")
    stitch_paths: dict[str, Path] = {}

    if engine == "zigzag" and adapter.available:
        for fmt in requested_formats:
            output_path = output_dir / f"design.{fmt}"
            if adapter.convert(clean_png, output_path, digit_config, fmt):
                stitch_paths[fmt] = output_path
        # A CLI can exit 0 and still emit a file pyembroidery cannot read. Validate
        # before the rest of the pipeline depends on it; invalid formats fall back.
        validated: dict[str, Path] = {}
        for fmt, path in stitch_paths.items():
            try:
                probe = pe.read(str(path))
                if probe is not None and any(int(stitch[2]) == pe.STITCH for stitch in probe.stitches):
                    validated[fmt] = path
                else:
                    log.warning("zigzag output %s has no readable stitches; discarding", path)
            except Exception as exc:  # noqa: BLE001
                log.warning("zigzag output %s is not readable (%s); discarding", path, exc)
        stitch_paths = validated
    if not stitch_paths:
        allow_fallback = bool(getattr(settings, "allow_fallback_digitizer", True))
        if engine == "zigzag" and not allow_fallback:
            raise DigitizeError(
                "ZigZag CLI is unavailable or failed and ALLOW_FALLBACK_DIGITIZER=false"
            )
        engine = "fallback-pyembroidery"
        log.info("stage3: using the pyembroidery fallback digitizer")
        pattern = _build_fallback_pattern(clean_png, digit_config, palette)
        stitch_paths = _write_formats(pattern, output_dir, requested_formats)
    elif len(stitch_paths) < len(requested_formats):
        # ZigZag succeeded for some formats; fill the rest with a vector conversion.
        primary = next(iter(stitch_paths.values()))
        for fmt in requested_formats:
            if fmt not in stitch_paths:
                try:
                    stitch_paths[fmt] = reformat_stitch_file(primary, output_dir / f"design.{fmt}")
                except Exception as exc:  # noqa: BLE001
                    log.warning("could not convert %s to %s: %s", primary, fmt, exc)

    if not stitch_paths:
        raise DigitizeError("digitizer produced no stitch files")

    primary_format = config.output_format if config.output_format in stitch_paths else requested_formats[0]
    primary_path = stitch_paths.get(primary_format) or next(iter(stitch_paths.values()))

    linter, stats = inspect_stitch_file(primary_path, config=digit_config, engine=engine)
    if config.auto_fit and abs(digit_config.width_mm - config.width_mm) > 0.1:
        linter.warnings.insert(
            0,
            LinterWarning(
                severity="info",
                code="auto_fit",
                message=(
                    f"已按绣框自动缩放：请求宽度 {config.width_mm} 毫米，实际 "
                    f"{linter.metrics.width_mm} × {linter.metrics.height_mm} 毫米。"
                ),
                suggestion="如需固定尺寸，关闭“自动适配绣框”并选择更大的绣框。",
            ),
        )
    preview_path = render_stitch_preview(primary_path, output_dir / "stage3_preview.png", palette)
    worksheet_path, worksheet_json_path = write_worksheet(
        output_html=output_dir / "worksheet.html",
        output_json=output_dir / "worksheet.json",
        project_id=project_id,
        revision_id=revision_id,
        config=digit_config,
        palette=palette,
        linter=linter,
        stats=stats,
        preview_path=preview_path,
        file_names=[path.name for path in stitch_paths.values()],
    )
    log.info(
        "stage3: engine=%s formats=%s stitches=%s %.1fx%.1fmm warnings=%s",
        engine,
        list(stitch_paths),
        linter.metrics.stitch_count,
        linter.metrics.width_mm,
        linter.metrics.height_mm,
        len(linter.warnings),
    )
    return DigitizeResult(
        stitch_paths=stitch_paths,
        primary_format=primary_format,
        preview_path=preview_path,
        worksheet_path=worksheet_path,
        worksheet_json_path=worksheet_json_path,
        linter=linter,
        engine=engine,
        thread_palette=palette,
        stats={
            **stats,
            "formats": list(stitch_paths),
            "requested_width_mm": config.width_mm,
            "effective_width_mm": digit_config.width_mm,
            "fitted_height_mm": fitted_height,
            "aspect_ratio": aspect_ratio,
            "auto_fit": config.auto_fit,
        },
    )
