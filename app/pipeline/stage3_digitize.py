"""Stage 3 - Engineered PNG-to-PES digitization, stitch preview and physical linting.

Primary engine: external ZigZag CLI (when installed), wrapped in a defensive
adapter. When ZigZag is unavailable, the built-in engineered Python digitizer
compiles quantized colour masks directly into machine-ready PES v6 (#PES0060)
and multi-format stitch files following embroidery physics:

1. Geometry classification (Distance Transform width & area):
   - fine_line (< 1.0 mm)       -> Bean / Triple Run (no underlay)
   - narrow_satin (1.0-2.5 mm)  -> Center Run + directional satin/narrow fill
   - wide_satin (2.5-7.0 mm)    -> Satin Column with Short Stitch Inset & Auto Split
   - micro_highlight (<= 10 mm2)-> Compact satin, exempt from cutting holes underneath
   - base_fill / secondary_fill -> Monotone-region Tatami Fill (0.25 brick stagger,
                                   3.8-4.0 mm stitch length, 45-90 deg angle contrast)
2. Z-axis layering & pull compensation:
   - Base fills -> secondary patches -> micro highlights -> top dark outlines &
     true perpendicular Satin Border (or Bean/Single outline) on silhouette.
   - Anisotropic directional pull compensation along each region's stitch angle.
   - Fabric preset adaptation (cotton / knit / cap / fleece / felt).
3. Continuous routing & physical fuse sanitizer:
   - Monotone strip decomposition + internal boundary underpath (eliminates
     row-by-row cross-air jumping on concave regions like cat ears).
   - Greedy nearest-neighbor component ordering.
   - 0.1 mm quantization, < 0.5 mm micro-stitch collapse, > 7.0 mm auto-split,
     explicit Tie-In / Tie-Off lock stitches and TRIM before long JUMPs.
4. PES v6 (#PES0060) extended RGB thread serialization (preserving exact thread
   RGB, catalog code, name and brand instead of PEC 44-colour index snapping).
5. Reverse-decoded stitch preview, sewing-order HTML/JSON worksheet (with thread
   consumption & home/commercial runtimes) and Physical Linter checks.
"""

from __future__ import annotations

import base64
import html
import json
import logging
import math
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

from app.models import LinterMetrics, LinterReport, LinterWarning, ProjectConfig, RegionOverride
from app.pipeline import hybrid_pes
from app.pipeline.palettes import rgb_to_lab
from app.pipeline.pes_writer import (
    RegionStitchBlock,
    inspect_pes_v6_structure,
    write_pes_v6_structured,
)
from app.pipeline.svg_exporter import export_editable_svg, extract_region_svg_paths

log = logging.getLogger(__name__)

SUPPORTED_FORMATS = ("pes", "dst", "jef", "vp3", "exp")
STITCH_STYLES = ("fill", "ripple", "contour", "meander", "cross_stitch", "centre_line")
OUTLINE_MODES = ("none", "single_run", "triple_run", "satin_border")

# Fabric physics profiles calibrated from Wilcom / Madeira / Embroidery Legacy baselines.
FABRIC_PROFILES: dict[str, dict[str, Any]] = {
    "cotton": {
        "label_zh": "棉布",
        "pull_comp_baseline_mm": 0.20,
        "density_scale": 1.00,
        "underlay_kind": "edge_tatami",
        "max_stitch_mm": 7.0,
        "target_tatami_len_mm": 4.0,
    },
    "knit": {
        "label_zh": "针织",
        "pull_comp_baseline_mm": 0.35,
        "density_scale": 1.06,
        "underlay_kind": "edge_tatami",
        "max_stitch_mm": 6.5,
        "target_tatami_len_mm": 3.8,
    },
    "cap": {
        "label_zh": "帽片",
        "pull_comp_baseline_mm": 0.30,
        "density_scale": 1.00,
        "underlay_kind": "edge_tatami",
        "max_stitch_mm": 6.5,
        "target_tatami_len_mm": 3.8,
    },
    "fleece": {
        "label_zh": "抓绒",
        "pull_comp_baseline_mm": 0.40,
        "density_scale": 1.08,
        "underlay_kind": "lattice",
        "max_stitch_mm": 7.0,
        "target_tatami_len_mm": 4.0,
    },
    "felt": {
        "label_zh": "毛毡",
        "pull_comp_baseline_mm": 0.20,
        "density_scale": 1.05,
        "underlay_kind": "edge",
        "max_stitch_mm": 7.0,
        "target_tatami_len_mm": 4.0,
    },
}

# Distinct Tatami fill angles separated by 45-60 deg to prevent unidirectional fabric
# pull distortion and create natural sheen contrast across adjacent fur layers.
LAYER_FILL_ANGLES: tuple[float, ...] = (15.0, 65.0, 120.0, 165.0, 40.0, 145.0, 85.0, 105.0)

MIN_PHYSICAL_STITCH_MM = 0.60  # Guarantees strictly >= 0.50 mm after 0.1 mm integer PEC rounding
MIN_PEC_UNITS = 5.2            # 0.52 mm in 0.1 mm PEC integer units (0 micro-stitches < 0.5 mm)
TACK_STITCH_LEN_MM = 0.85      # Safe lock/tack step (>= 0.60 mm, compact knot)
SHORT_CONNECT_MM = 2.2         # Short hop threshold without trim/lock
UNDERPATH_MAX_MM = 16.0        # Max hidden travel under future layers or same colour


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
    editable_svg_path: Path | None = None
    regions_json_path: Path | None = None
    regions: list[dict[str, Any]] = field(default_factory=list)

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

    def probe(self) -> "ZigZagAdapter":
        if self._probed:
            return self
        self._probed = True
        if not shutil.which(self.binary) and not Path(self.binary).exists():
            log.info("zigzag binary %r not found; engineered pyembroidery digitizer will be used", self.binary)
            return self
        try:
            version = subprocess.run(
                [self.binary, "--version"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            out = (version.stdout or version.stderr).strip()
            self._version = out.splitlines()[0] if out else ""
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
        return args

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
# Geometry & polyline primitives (millimetre space)
# ---------------------------------------------------------------------------
PointMM = tuple[float, float]


def _read_rgba(path: Path) -> np.ndarray:
    return np.array(Image.open(path).convert("RGBA"))


def _fitted_design_size(clean_png: Path, config: ProjectConfig) -> tuple[float, float, float]:
    """Return a width that preserves aspect ratio and fits 92% of the hoop."""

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


def _luminance_l(rgb: tuple[int, int, int]) -> float:
    return float(rgb_to_lab(rgb)[0])


def _resample_polyline_mm(
    points: Sequence[PointMM],
    step_mm: float,
    *,
    closed: bool = False,
) -> list[PointMM]:
    """Resample a polyline by uniform arc length in mm."""

    if len(points) < 2:
        return list(points)
    pts = list(points)
    if closed and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) > 1e-4:
        pts.append(pts[0])
    step = max(0.35, float(step_mm))

    out: list[PointMM] = [pts[0]]
    carry = 0.0
    for idx in range(len(pts) - 1):
        ax, ay = pts[idx]
        bx, by = pts[idx + 1]
        seg_len = math.hypot(bx - ax, by - ay)
        if seg_len < 1e-6:
            continue
        pos = step - carry
        while pos <= seg_len + 1e-6:
            t = min(1.0, pos / seg_len)
            out.append((ax + (bx - ax) * t, ay + (by - ay) * t))
            pos += step
        carry = seg_len - (pos - step)
    if closed:
        if len(out) >= 2 and math.hypot(out[-1][0] - out[0][0], out[-1][1] - out[0][1]) < step * 0.45:
            out[-1] = out[0]
        else:
            out.append(out[0])
    else:
        if math.hypot(out[-1][0] - pts[-1][0], out[-1][1] - pts[-1][1]) > step * 0.45:
            out.append(pts[-1])
        else:
            out[-1] = pts[-1]
    return out


def _smooth_closed_contour_mm(points: Sequence[PointMM], iterations: int = 2) -> list[PointMM]:
    """Laplacian-preserving gentle smoothing for closed mm contours so normals don't jitter."""

    pts = list(points)
    if len(pts) > 2 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-4:
        pts = pts[:-1]
    n = len(pts)
    if n < 5:
        return pts + ([pts[0]] if pts else [])
    arr = np.asarray(pts, dtype=np.float64)
    for _ in range(iterations):
        prev_pts = np.roll(arr, 1, axis=0)
        next_pts = np.roll(arr, -1, axis=0)
        arr = 0.5 * arr + 0.25 * (prev_pts + next_pts)
    result = [(float(p[0]), float(p[1])) for p in arr]
    result.append(result[0])
    return result


def _bean_run_points(points: Sequence[PointMM]) -> list[PointMM]:
    """Convert a polyline into 3x Bean / Triple Stitch (forward-back-forward)."""

    if len(points) < 2:
        return list(points)
    out: list[PointMM] = [points[0]]
    for idx in range(len(points) - 1):
        a = points[idx]
        b = points[idx + 1]
        out.append(b)
        out.append(a)
        out.append(b)
    return out


def _extract_contours_mm(
    mask: np.ndarray,
    *,
    x0: int,
    y0: int,
    mm_per_px: float,
    min_perimeter_mm: float = 2.0,
) -> list[list[PointMM]]:
    contours, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    result: list[list[PointMM]] = []
    for cnt in sorted(contours, key=cv2.contourArea, reverse=True):
        if len(cnt) < 3:
            continue
        arc_mm = cv2.arcLength(cnt, True) * mm_per_px
        if arc_mm < min_perimeter_mm:
            continue
        eps_px = max(0.7, 0.22 / max(mm_per_px, 1e-6))
        approx = cv2.approxPolyDP(cnt, eps_px, True).reshape(-1, 2)
        if len(approx) < 3:
            approx = cnt.reshape(-1, 2)
        pts = [((float(px) - x0) * mm_per_px, (float(py) - y0) * mm_per_px) for px, py in approx]
        pts.append(pts[0])
        result.append(pts)
    return result


def _directional_pull_comp_mask(
    component: np.ndarray,
    *,
    angle_deg: float,
    pull_comp_mm: float,
    mm_per_px: float,
    clip_mask: np.ndarray,
) -> np.ndarray:
    """Anisotropic pull compensation: dilate along the stitch direction only.

    Embroidery fabric contracts parallel to stitch direction; expanding the colour
    mask by pull_comp_mm along (cos theta, sin theta) prevents white gaps at seams
    without bloating perpendicular edges.
    """

    if pull_comp_mm <= 0.04:
        return component
    radius_px = int(round(pull_comp_mm / max(mm_per_px, 1e-6)))
    if radius_px < 1:
        return component
    radius_px = min(radius_px, 12)
    ksize = 2 * radius_px + 1
    kernel = np.zeros((ksize, ksize), dtype=np.uint8)
    rad = math.radians(angle_deg)
    dx = math.cos(rad) * radius_px
    dy = math.sin(rad) * radius_px
    cx, cy = radius_px, radius_px
    p1 = (int(round(cx - dx)), int(round(cy - dy)))
    p2 = (int(round(cx + dx)), int(round(cy + dy)))
    cv2.line(kernel, p1, p2, 1, thickness=1)
    # Also add a tiny 1 px isotropic cushion when pull_comp >= 0.25 mm for seam overlap.
    if pull_comp_mm >= 0.25 and radius_px >= 2:
        cv2.circle(kernel, (cx, cy), max(1, radius_px // 3), 1, thickness=-1)
    dilated = cv2.dilate(component, kernel, iterations=1)
    return (dilated & clip_mask).astype(np.uint8)


def _satin_column_along_contour(
    contour_mm: Sequence[PointMM],
    *,
    width_mm: float,
    spacing_mm: float,
    pull_comp_mm: float,
    max_stitch_mm: float,
    include_underlay: bool = True,
) -> list[list[PointMM]]:
    """Generate a true perpendicular Satin Column with Short Stitch Inset & Auto Split.

    Note on Madeira density conversion: peak-to-peak rail spacing S (e.g. 0.40 mm)
    produces 2 / S needle drops per mm (50 stitches/cm) because each cycle drops
    once on the outer rail and once on the inner rail.
    """

    smoothed = _smooth_closed_contour_mm(contour_mm, iterations=4)
    # Peak-to-peak spacing along centerline.
    satin_spacing = max(0.35, min(0.55, spacing_mm))
    resampled = _resample_polyline_mm(smoothed, satin_spacing, closed=True)
    if len(resampled) < 4:
        return []
    # Drop duplicate closing point for cyclic normal computation.
    ring = resampled[:-1]
    n = len(ring)
    if n < 3:
        return []

    eff_width = max(1.2, width_mm + pull_comp_mm)
    hw_base = eff_width * 0.5
    arr = np.asarray(ring, dtype=np.float64)

    # Smooth outward normals over a wider 5-point window so local pixel kinks
    # cannot flip normals into starburst spikes on concave corners.
    win = min(3, max(1, n // 12))
    prev_p = np.roll(arr, win, axis=0)
    next_p = np.roll(arr, -win, axis=0)
    tangents = next_p - prev_p
    norms = np.hypot(tangents[:, 0], tangents[:, 1])
    norms = np.where(norms < 1e-6, 1.0, norms)
    tx = tangents[:, 0] / norms
    ty = tangents[:, 1] / norms
    nx = -ty
    ny = tx

    # Compute local curvature cosine to gently taper column width at extreme hairpins.
    t_prev = np.roll(np.column_stack([tx, ty]), 1, axis=0)
    t_next = np.roll(np.column_stack([tx, ty]), -1, axis=0)
    cos_turn = np.clip(t_prev[:, 0] * t_next[:, 0] + t_prev[:, 1] * t_next[:, 1], -1.0, 1.0)
    taper = np.where(cos_turn < 0.75, 0.70 + 0.30 * np.maximum(0.0, cos_turn) / 0.75, 1.0)
    hw_arr = hw_base * taper

    outer = np.column_stack([arr[:, 0] + hw_arr * nx, arr[:, 1] + hw_arr * ny])
    inner = np.column_stack([arr[:, 0] - hw_arr * nx, arr[:, 1] - hw_arr * ny])

    paths: list[list[PointMM]] = []

    # Underlay: Center Run for narrow satin (< 2.5 mm), inset Edge Run for wider (>= 2.5 mm).
    if include_underlay and eff_width >= 1.5:
        if eff_width < 2.5:
            center_pts = _resample_polyline_mm(smoothed, 2.2, closed=True)
            if len(center_pts) >= 2:
                paths.append(center_pts)
        else:
            inset_hw = np.maximum(0.35, hw_arr - 0.50)
            edge_a = [(float(arr[i, 0] + inset_hw[i] * nx[i]), float(arr[i, 1] + inset_hw[i] * ny[i])) for i in range(n)]
            edge_a.append(edge_a[0])
            edge_a_res = _resample_polyline_mm(edge_a, 2.4, closed=True)
            if len(edge_a_res) >= 2:
                paths.append(edge_a_res)

    # Satin zigzag with Short Stitch Inset on tight inner turns and Auto Split if > max_stitch_mm.
    satin_pts: list[PointMM] = []
    need_split = eff_width > max_stitch_mm
    for i in range(n + 1):
        idx = i % n
        prev_idx = (i - 1) % n
        hw_i = float(hw_arr[idx])
        o_pt = (float(outer[idx, 0]), float(outer[idx, 1]))
        i_pt = (float(inner[idx, 0]), float(inner[idx, 1]))

        # Short Stitch Inset: when inner curve compresses below 0.60 mm step, pull alternate
        # inner drops partway back toward the centerline to prevent needle-hole pileup.
        inner_step = float(math.hypot(inner[idx, 0] - inner[prev_idx, 0], inner[idx, 1] - inner[prev_idx, 1]))
        outer_step = float(math.hypot(outer[idx, 0] - outer[prev_idx, 0], outer[idx, 1] - outer[prev_idx, 1]))
        if i % 2 == 1:
            if inner_step < 0.60:
                i_pt = (float(arr[idx, 0] - 0.35 * hw_i * nx[idx]), float(arr[idx, 1] - 0.35 * hw_i * ny[idx]))
            elif outer_step < 0.60:
                o_pt = (float(arr[idx, 0] + 0.35 * hw_i * nx[idx]), float(arr[idx, 1] + 0.35 * hw_i * ny[idx]))

        if need_split:
            frac = 0.15 if (i % 2 == 0) else -0.15
            m_pt = (float(arr[idx, 0] + frac * hw_i * nx[idx]), float(arr[idx, 1] + frac * hw_i * ny[idx]))
            satin_pts.extend([o_pt, m_pt, i_pt])
        else:
            satin_pts.extend([o_pt, i_pt])

    if len(satin_pts) >= 2:
        paths.append(satin_pts)
    return paths


# ---------------------------------------------------------------------------
# Monotone-Region Continuous Tatami Fill Engine
# ---------------------------------------------------------------------------
@dataclass
class _MonotoneStrip:
    strip_id: int
    # Each row tuple: (row_idx, y_rot, x_start_rot, x_end_rot)
    rows: list[tuple[int, float, float, float]] = field(default_factory=list)
    neighbors: set[int] = field(default_factory=set)


def _walk_contour_underpath(
    contour_mm: list[PointMM],
    start_mm: PointMM,
    end_mm: PointMM,
    *,
    step_mm: float = 2.4,
    max_walk_mm: float = 48.0,
) -> list[PointMM] | None:
    """Find the shorter arc along a component's eroded boundary connecting two strips.

    Returns a running-stitch underpath hidden inside the same colour region, or None
    if the detour exceeds max_walk_mm.
    """

    if len(contour_mm) < 4:
        return None
    ring = contour_mm[:-1] if math.hypot(contour_mm[0][0] - contour_mm[-1][0], contour_mm[0][1] - contour_mm[-1][1]) < 1e-4 else contour_mm
    n = len(ring)
    if n < 3:
        return None
    arr = np.asarray(ring, dtype=np.float64)
    d_start = np.hypot(arr[:, 0] - start_mm[0], arr[:, 1] - start_mm[1])
    d_end = np.hypot(arr[:, 0] - end_mm[0], arr[:, 1] - end_mm[1])
    i_start = int(np.argmin(d_start))
    i_end = int(np.argmin(d_end))

    # Only use boundary walk if both endpoints are reasonably close to this contour.
    if d_start[i_start] > 5.0 or d_end[i_end] > 5.0:
        return None

    # Forward arc vs backward arc around the ring.
    if i_start <= i_end:
        arc_fwd = ring[i_start : i_end + 1]
        arc_bwd = list(reversed(ring[: i_start + 1])) + list(reversed(ring[i_end:]))
    else:
        arc_fwd = ring[i_start:] + ring[: i_end + 1]
        arc_bwd = list(reversed(ring[i_end : i_start + 1]))

    def _arc_len(pts: Sequence[PointMM]) -> float:
        return sum(math.hypot(pts[k + 1][0] - pts[k][0], pts[k + 1][1] - pts[k][1]) for k in range(len(pts) - 1))

    len_fwd = _arc_len(arc_fwd)
    len_bwd = _arc_len(arc_bwd)
    chosen = arc_fwd if len_fwd <= len_bwd else arc_bwd
    chosen_len = min(len_fwd, len_bwd)
    if chosen_len > max_walk_mm:
        return None

    full = [start_mm] + list(chosen) + [end_mm]
    return _resample_polyline_mm(full, step_mm, closed=False)


def _tatami_fill_paths(
    component: np.ndarray,
    *,
    x0: int,
    y0: int,
    mm_per_px: float,
    angle_deg: float,
    density_mm: float,
    stitch_len_mm: float = 3.8,
    stagger_offset: float = 0.25,
    start_hint_mm: PointMM | None = None,
) -> list[list[PointMM]]:
    """Continuous monotone-region Tatami Fill with 0.25 brick stagger and underpath routing.

    Decomposes rotated scanline spans into monotone strips whenever a shape branches
    (e.g. left ear & right ear of a cat), fills each branch completely in one unbroken
    serpentine pass, and routes between sibling strips internally along the component's
    eroded boundary instead of jumping back and forth across empty air.
    """

    ys, xs = np.where(component > 0)
    if len(ys) == 0:
        return []

    # Crop tightly around the component with small padding for fast rotation.
    pad = 4
    cy0 = max(0, int(ys.min()) - pad)
    cy1 = min(component.shape[0] - 1, int(ys.max()) + pad)
    cx0 = max(0, int(xs.min()) - pad)
    cx1 = min(component.shape[1] - 1, int(xs.max()) + pad)
    crop = component[cy0 : cy1 + 1, cx0 : cx1 + 1]
    ch, cw = crop.shape

    # Rotate crop by -angle_deg so scanlines become horizontal.
    center = (cw * 0.5, ch * 0.5)
    mat = cv2.getRotationMatrix2D(center, -angle_deg, 1.0)
    cos_a = abs(mat[0, 0])
    sin_a = abs(mat[0, 1])
    new_w = int(math.ceil(ch * sin_a + cw * cos_a)) + 2
    new_h = int(math.ceil(ch * cos_a + cw * sin_a)) + 2
    mat[0, 2] += (new_w * 0.5) - center[0]
    mat[1, 2] += (new_h * 0.5) - center[1]
    rotated = cv2.warpAffine(crop, mat, (new_w, new_h), flags=cv2.INTER_NEAREST, borderValue=0)
    inv_mat = cv2.invertAffineTransform(mat)

    def rot_to_mm(rx: float, ry: float) -> PointMM:
        ox = inv_mat[0, 0] * rx + inv_mat[0, 1] * ry + inv_mat[0, 2] + cx0
        oy = inv_mat[1, 0] * rx + inv_mat[1, 1] * ry + inv_mat[1, 2] + cy0
        return ((ox - x0) * mm_per_px, (oy - y0) * mm_per_px)

    rys, rxs = np.where(rotated > 0)
    if len(rys) == 0:
        return []
    ry_min, ry_max = int(rys.min()), int(rys.max())

    spacing_px = max(1.2, density_mm / max(mm_per_px, 1e-6))
    min_run_px = max(1.0, 0.55 / max(mm_per_px, 1e-6))
    stitch_len_px = max(3.0, stitch_len_mm / max(mm_per_px, 1e-6))
    min_end_px = max(1.0, 1.0 / max(mm_per_px, 1e-6))

    # Extract scan rows and decompose into monotone strips.
    strips: list[_MonotoneStrip] = []
    active: list[_MonotoneStrip] = []

    y_pos = ry_min + spacing_px * 0.5
    row_idx = 0
    while y_pos <= ry_max + 0.5:
        yi = min(new_h - 1, max(0, int(round(y_pos))))
        row = rotated[yi]
        if row.any():
            padded = np.concatenate(([0], (row > 0).astype(np.int8), [0]))
            diff = np.diff(padded)
            starts = np.where(diff == 1)[0]
            ends = np.where(diff == -1)[0] - 1
            runs = [(float(s), float(e)) for s, e in zip(starts, ends) if (e - s) >= min_run_px]
        else:
            runs = []

        if not runs:
            active = []
            y_pos += spacing_px
            row_idx += 1
            continue

        # Bipartite overlap between active strips and current row runs.
        strip_to_runs: dict[int, list[int]] = {i: [] for i in range(len(active))}
        run_to_strips: dict[int, list[int]] = {j: [] for j in range(len(runs))}
        for i, st in enumerate(active):
            _, _, s_a, e_a = st.rows[-1]
            for j, (s_b, e_b) in enumerate(runs):
                if min(e_a, e_b) >= max(s_a, s_b) - 1.0:
                    strip_to_runs[i].append(j)
                    run_to_strips[j].append(i)

        next_active: list[_MonotoneStrip] = []
        matched_runs: set[int] = set()

        # 1-to-1 continuous extensions stay in the same monotone strip.
        for i, st in enumerate(active):
            r_list = strip_to_runs[i]
            if len(r_list) == 1 and len(run_to_strips[r_list[0]]) == 1:
                j = r_list[0]
                s_b, e_b = runs[j]
                st.rows.append((row_idx, y_pos, s_b, e_b))
                next_active.append(st)
                matched_runs.add(j)

        # Splits, merges, or brand-new runs start fresh strips linked in adjacency graph.
        for j, (s_b, e_b) in enumerate(runs):
            if j in matched_runs:
                continue
            new_strip = _MonotoneStrip(strip_id=len(strips), rows=[(row_idx, y_pos, s_b, e_b)])
            strips.append(new_strip)
            for parent_i in run_to_strips[j]:
                parent_strip = active[parent_i]
                new_strip.neighbors.add(parent_strip.strip_id)
                parent_strip.neighbors.add(new_strip.strip_id)
            next_active.append(new_strip)

        active = next_active
        y_pos += spacing_px
        row_idx += 1

    if not strips:
        return []

    # Precompute eroded interior contour of the component for hidden boundary underpaths.
    erode_px = max(1, int(round(0.35 / max(mm_per_px, 1e-6))))
    k_erode = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * erode_px + 1, 2 * erode_px + 1))
    eroded = cv2.erode(crop, k_erode, iterations=1)
    if not eroded.any():
        eroded = crop
    eroded_contours = _extract_contours_mm(eroded, x0=x0 - cx0, y0=y0 - cy0, mm_per_px=mm_per_px, min_perimeter_mm=1.0)
    main_underpath_contour = eroded_contours[0] if eroded_contours else []

    def _strip_points_mm(strip: _MonotoneStrip, reverse_rows: bool, start_right: bool) -> list[PointMM]:
        rows_seq = list(reversed(strip.rows)) if reverse_rows else strip.rows
        pts_mm: list[PointMM] = []
        flip = start_right
        for r_idx, ry, s_x, e_x in rows_seq:
            # 0.25 brick stagger pattern: phase shifts cleanly across 4 rows.
            phase = ((r_idx % 4) * stagger_offset) * stitch_len_px
            first_k = math.ceil((s_x + min_end_px - phase) / stitch_len_px)
            interior: list[float] = []
            k = first_k
            while True:
                x_val = phase + k * stitch_len_px
                if x_val >= e_x - min_end_px:
                    break
                if x_val > s_x + min_end_px:
                    interior.append(x_val)
                k += 1
            row_xs = [s_x] + interior + [e_x]
            if flip:
                row_xs.reverse()
            for rx in row_xs:
                pts_mm.append(rot_to_mm(rx, ry))
            flip = not flip
        return pts_mm

    def _strip_endpoints(strip: _MonotoneStrip) -> tuple[PointMM, PointMM, PointMM, PointMM]:
        _, ry0, s0, e0 = strip.rows[0]
        _, ry1, s1, e1 = strip.rows[-1]
        return (rot_to_mm(s0, ry0), rot_to_mm(e0, ry0), rot_to_mm(s1, ry1), rot_to_mm(e1, ry1))

    # Traverse strips prioritizing graph adjacency (zero jumps at forks!) then nearest unvisited.
    unvisited = set(range(len(strips)))
    current_pos: PointMM | None = start_hint_mm
    last_strip_id: int | None = None
    paths: list[list[PointMM]] = []
    current_chain: list[PointMM] = []

    while unvisited:
        # Prefer adjacent unvisited strips so forks/merges connect smoothly.
        candidates = (
            [sid for sid in strips[last_strip_id].neighbors if sid in unvisited]
            if last_strip_id is not None
            else []
        )
        if not candidates:
            candidates = sorted(unvisited)

        # Choose candidate & entry corner closest to current_pos.
        best_choice: tuple[float, int, bool, bool] | None = None
        for sid in candidates:
            tl, tr, bl, br = _strip_endpoints(strips[sid])
            options = [
                (tl, False, False),
                (tr, False, True),
                (bl, True, False),
                (br, True, True),
            ]
            for pt, rev_rows, start_r in options:
                d = math.hypot(pt[0] - current_pos[0], pt[1] - current_pos[1]) if current_pos else (pt[1] * 1000.0 + pt[0])
                if best_choice is None or d < best_choice[0]:
                    best_choice = (d, sid, rev_rows, start_r)

        assert best_choice is not None
        dist_to_next, chosen_sid, rev_rows, start_r = best_choice
        unvisited.remove(chosen_sid)
        strip_pts = _strip_points_mm(strips[chosen_sid], rev_rows, start_r)
        if len(strip_pts) < 2:
            last_strip_id = chosen_sid
            continue

        if not current_chain:
            current_chain = list(strip_pts)
        else:
            prev_end = current_chain[-1]
            next_start = strip_pts[0]
            direct_d = math.hypot(next_start[0] - prev_end[0], next_start[1] - prev_end[1])

            # Check if straight line stays inside the component mask (safe internal travel).
            direct_inside = False
            if direct_d <= 8.0:
                samples = max(3, int(math.ceil(direct_d / 0.8)))
                inside_ok = True
                for s_i in range(1, samples):
                    t = s_i / float(samples)
                    mx = prev_end[0] + (next_start[0] - prev_end[0]) * t
                    my = prev_end[1] + (next_start[1] - prev_end[1]) * t
                    px = int(round(mx / mm_per_px + x0)) - cx0
                    py = int(round(my / mm_per_px + y0)) - cy0
                    if not (0 <= py < ch and 0 <= px < cw and crop[py, px] > 0):
                        inside_ok = False
                        break
                direct_inside = inside_ok

            if direct_d <= 2.2 or direct_inside:
                if direct_d > 3.5:
                    bridge = _resample_polyline_mm([prev_end, next_start], 2.5, closed=False)
                    current_chain.extend(bridge[1:])
                current_chain.extend(strip_pts)
            else:
                # Route via hidden boundary underpath along the same colour mask!
                underpath = _walk_contour_underpath(
                    main_underpath_contour, prev_end, next_start, step_mm=2.5, max_walk_mm=48.0
                )
                if underpath and len(underpath) >= 2:
                    current_chain.extend(underpath[1:])
                    current_chain.extend(strip_pts[1:])
                else:
                    # Too far apart even around contour -> clean break (Lock -> TRIM -> JUMP -> Tack).
                    paths.append(current_chain)
                    current_chain = list(strip_pts)

        current_pos = current_chain[-1]
        last_strip_id = chosen_sid

    if len(current_chain) >= 2:
        paths.append(current_chain)
    return paths


def _generate_underlay_paths(
    component: np.ndarray,
    *,
    x0: int,
    y0: int,
    mm_per_px: float,
    fill_angle_deg: float,
    area_mm2: float,
    p80_width_mm: float,
    config: ProjectConfig,
    fabric: dict[str, Any],
) -> list[list[PointMM]]:
    """Generate physics-calibrated underlay following anti-overstacking rules."""

    if config.underlay == "none":
        return []
    # Never add underlay to micro details (< 1.2 mm wide or < 12 mm2 area).
    if p80_width_mm < 1.2 or area_mm2 < 12.0:
        return []

    paths: list[list[PointMM]] = []
    inset_px = max(1, int(round(0.45 / max(mm_per_px, 1e-6))))
    k_inset = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * inset_px + 1, 2 * inset_px + 1))
    inset_mask = cv2.erode(component, k_inset, iterations=1)
    if not inset_mask.any():
        return []

    # Narrow strips (1.2 - 2.5 mm): lightweight Center/Edge Run only.
    if p80_width_mm < 2.5 or config.underlay == "edge":
        for cnt in _extract_contours_mm(inset_mask, x0=x0, y0=y0, mm_per_px=mm_per_px, min_perimeter_mm=4.0):
            res = _resample_polyline_mm(cnt, 2.5, closed=True)
            if len(res) >= 3:
                paths.append(res)
        return paths

    # Standard fill regions (>= 2.5 mm): Edge Run + optional sparse 90-deg orthogonal Tatami.
    for cnt in _extract_contours_mm(inset_mask, x0=x0, y0=y0, mm_per_px=mm_per_px, min_perimeter_mm=5.0):
        res = _resample_polyline_mm(cnt, 2.6, closed=True)
        if len(res) >= 3:
            paths.append(res)

    underlay_kind = fabric.get("underlay_kind", "edge_tatami")
    if area_mm2 >= 50.0 and config.underlay in ("auto", "center"):
        if underlay_kind == "lattice":
            # High-pile fleece: light double lattice (+45/-45) to compress nap.
            for delta in (45.0, -45.0):
                paths.extend(
                    _tatami_fill_paths(
                        inset_mask,
                        x0=x0,
                        y0=y0,
                        mm_per_px=mm_per_px,
                        angle_deg=(fill_angle_deg + delta) % 180.0,
                        density_mm=3.2,
                        stitch_len_mm=4.5,
                    )
                )
        elif underlay_kind == "edge_tatami":
            # Cotton / knit / cap: single sparse 90-deg orthogonal Tatami (2.8-3.2 mm spacing).
            paths.extend(
                _tatami_fill_paths(
                    inset_mask,
                    x0=x0,
                    y0=y0,
                    mm_per_px=mm_per_px,
                    angle_deg=(fill_angle_deg + 90.0) % 180.0,
                    density_mm=3.0,
                    stitch_len_mm=4.5,
                )
            )
    return paths


def _fine_line_paths(
    component: np.ndarray,
    *,
    x0: int,
    y0: int,
    mm_per_px: float,
    bean: bool = True,
) -> list[list[PointMM]]:
    """Sew thin strokes (< 1.1 mm) as clean Bean / Single Run instead of micro-scanlines."""

    contours = _extract_contours_mm(component, x0=x0, y0=y0, mm_per_px=mm_per_px, min_perimeter_mm=1.8)
    paths: list[list[PointMM]] = []
    for cnt in contours:
        # Take half-loop centerline approximation or clean perimeter run depending on length.
        res = _resample_polyline_mm(cnt, 1.8, closed=True)
        if len(res) < 2:
            continue
        paths.append(_bean_run_points(res) if bean else res)
    return paths


def _cross_stitch_paths(
    component: np.ndarray,
    *,
    x0: int,
    y0: int,
    mm_per_px: float,
    cell_mm: float = 2.0,
) -> list[list[PointMM]]:
    """True gridded cross-stitch (X) fill for cross_stitch style."""

    ys, xs = np.where(component > 0)
    if len(ys) == 0:
        return []
    step_px = max(2, int(round(cell_mm / max(mm_per_px, 1e-6))))
    y_min, y_max = int(ys.min()), int(ys.max())
    x_min, x_max = int(xs.min()), int(xs.max())
    pts: list[PointMM] = []
    row_i = 0
    for py in range(y_min + step_px // 2, y_max + 1, step_px):
        xs_row = list(range(x_min + step_px // 2, x_max + 1, step_px))
        if row_i % 2 == 1:
            xs_row.reverse()
        for px in xs_row:
            if py < component.shape[0] and px < component.shape[1] and component[py, px] > 0:
                cx = (px - x0) * mm_per_px
                cy = (py - y0) * mm_per_px
                h = cell_mm * 0.45
                pts.extend([(cx - h, cy - h), (cx + h, cy + h), (cx + h, cy - h), (cx - h, cy + h)])
        row_i += 1
    return [pts] if len(pts) >= 2 else []


# ---------------------------------------------------------------------------
# Physical Fuse Sanitizer + PES v6 Pattern Compiler
# ---------------------------------------------------------------------------
def _sanitize_polyline_mm(
    points: Sequence[PointMM],
    *,
    max_stitch_mm: float,
    min_stitch_mm: float = MIN_PHYSICAL_STITCH_MM,
) -> list[PointMM]:
    """Enforce both physical stitch fuses:

    1. Auto-split any segment > max_stitch_mm (7.0 mm / 6.5 mm) into balanced sub-steps.
    2. Collapse consecutive micro-stitches < min_stitch_mm (0.55 mm -> >= 0.5 mm after
       0.1 mm quantization) so the needle never shreds fabric in the same hole.
    """

    if len(points) < 2:
        return []

    # Fuse 1: split overlong segments evenly.
    split_pts: list[PointMM] = [points[0]]
    for idx in range(1, len(points)):
        ax, ay = split_pts[-1]
        bx, by = points[idx]
        d = math.hypot(bx - ax, by - ay)
        if d > max_stitch_mm:
            n_seg = int(math.ceil(d / max_stitch_mm))
            for k in range(1, n_seg + 1):
                t = k / float(n_seg)
                split_pts.append((ax + (bx - ax) * t, ay + (by - ay) * t))
        else:
            split_pts.append((bx, by))

    # Fuse 2: collapse micro-stitches < min_stitch_mm.
    clean: list[PointMM] = [split_pts[0]]
    for pt in split_pts[1:]:
        if math.hypot(pt[0] - clean[-1][0], pt[1] - clean[-1][1]) >= min_stitch_mm:
            clean.append(pt)
    if len(clean) < 2:
        # Preserve tiny valid feature if end-to-end >= min_stitch_mm.
        if math.hypot(split_pts[-1][0] - split_pts[0][0], split_pts[-1][1] - split_pts[0][1]) >= min_stitch_mm:
            return [split_pts[0], split_pts[-1]]
        return []
    return clean


def _tack_points(p0: PointMM, p1: PointMM, step_mm: float = TACK_STITCH_LEN_MM) -> list[PointMM]:
    """Generate a compact tie-in tack stitch along p0 -> p1 (safe >= 0.6 mm)."""

    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    d = math.hypot(dx, dy)
    if d < 1e-4:
        return []
    step = min(step_mm, max(MIN_PHYSICAL_STITCH_MM, d * 0.45))
    mid = (p0[0] + dx / d * step, p0[1] + dy / d * step)
    if math.hypot(mid[0] - p0[0], mid[1] - p0[1]) < MIN_PHYSICAL_STITCH_MM:
        return []
    return [mid, p0]


def _lock_points(p_prev: PointMM, p_end: PointMM, step_mm: float = TACK_STITCH_LEN_MM) -> list[PointMM]:
    """Generate a compact tie-off lock stitch back along p_end -> p_prev (safe >= 0.6 mm)."""

    dx, dy = p_prev[0] - p_end[0], p_prev[1] - p_end[1]
    d = math.hypot(dx, dy)
    if d < 1e-4:
        return []
    step = min(step_mm, max(MIN_PHYSICAL_STITCH_MM, d * 0.45))
    back = (p_end[0] + dx / d * step, p_end[1] + dy / d * step)
    if math.hypot(back[0] - p_end[0], back[1] - p_end[1]) < MIN_PHYSICAL_STITCH_MM:
        return []
    return [back, p_end]


def _make_emb_thread(entry: dict[str, Any], thread_brand: str) -> pe.EmbThread:
    thread = pe.EmbThread()
    hex_val = entry.get("thread_hex") or entry.get("cluster_hex") or "#333333"
    thread.set_hex_color(hex_val)
    if entry.get("thread_code"):
        thread.catalog_number = str(entry["thread_code"])
    if entry.get("thread_name"):
        thread.description = str(entry["thread_name"])
    if thread_brand and thread_brand != "none":
        thread.brand = thread_brand.capitalize()
        thread.chart = thread_brand.upper()
    return thread


# ---------------------------------------------------------------------------
# Component classification, deterministic region IDs & Z-axis sewing compiler
# ---------------------------------------------------------------------------
POSITION_LABELS_ZH: dict[str, str] = {
    "top_left": "左上",
    "top_center": "中上",
    "top_right": "右上",
    "mid_left": "左中",
    "center": "居中",
    "mid_right": "右中",
    "bottom_left": "左下",
    "bottom_center": "中下",
    "bottom_right": "右下",
}

ROLE_LABELS_ZH: dict[str, str] = {
    "base_fill": "大面积底色填充",
    "secondary_fill": "次级色块填充",
    "wide_satin": "宽缎面/暗部块",
    "narrow_satin": "窄缎带",
    "fine_line": "细线重针",
    "micro_highlight": "微高光点",
    "satin_border": "外轮廓缎面边框",
    "triple_run": "外轮廓三倍重针",
    "single_run": "外轮廓单平针",
}


def _position_tag(cx_mm: float, cy_mm: float, width_mm: float, height_mm: float) -> tuple[str, str]:
    rx = cx_mm / max(width_mm, 1e-6)
    ry = cy_mm / max(height_mm, 1e-6)
    row = "top" if ry < 0.34 else ("bottom" if ry > 0.67 else "mid")
    col = "left" if rx < 0.34 else ("right" if rx > 0.67 else "center")
    tag = "center" if (row == "mid" and col == "center") else f"{row}_{col}"
    return tag, POSITION_LABELS_ZH.get(tag, tag)


def _slug_code(entry: dict[str, Any]) -> str:
    raw = str(entry.get("thread_code") or entry.get("thread_hex") or entry.get("cluster_hex") or "col")
    cleaned = "".join(ch for ch in raw if ch.isalnum()).lower()
    return cleaned or "col"


def _resolve_region_override(
    region_id: str,
    entry: dict[str, Any],
    config: ProjectConfig,
) -> RegionOverride | None:
    """Resolve per-region override with optional colour-wide fallback (`color:<code>` / `color:#hex`)."""

    if not config.region_overrides:
        return None
    base: dict[str, Any] = {}
    code = str(entry.get("thread_code") or "").strip()
    hex_val = str(entry.get("thread_hex") or entry.get("cluster_hex") or "").strip()
    for key in (
        f"color:{code}" if code else "",
        f"color:{hex_val.lower()}" if hex_val else "",
        f"color:{hex_val.upper()}" if hex_val else "",
    ):
        if key and key in config.region_overrides:
            base.update(config.region_overrides[key].model_dump(exclude_none=True))
    if region_id in config.region_overrides:
        base.update(config.region_overrides[region_id].model_dump(exclude_none=True))
    if not base:
        return None
    return RegionOverride(**base)


@dataclass
class _RegionJob:
    region_id: str
    color_index: int
    entry: dict[str, Any]
    mask: np.ndarray
    area_mm2: float
    max_width_mm: float
    p80_width_mm: float
    centroid_mm: PointMM
    bbox_mm: tuple[float, float, float, float]
    position_tag: str
    position_zh: str
    role: str  # base_fill | secondary_fill | wide_satin | narrow_satin | fine_line | micro_highlight | satin_border
    z_layer: int  # 1=base, 2=secondary, 3=micro_highlight, 4=top_outline, 5=top_catchlight
    loops_mm: list[list[PointMM]] = field(default_factory=list)
    is_stroke_only: bool = False
    stroke_width_mm: float = 2.2
    border_contour_mm: list[PointMM] | None = None


@dataclass
class _CompiledPattern:
    pattern: pe.EmbPattern
    sewing_palette: list[dict[str, Any]]
    region_blocks: list[RegionStitchBlock]
    svg_layers: list[dict[str, Any]]
    regions_catalog: list[dict[str, Any]]
    width_mm: float
    height_mm: float


def _classify_and_plan_regions(
    rgba: np.ndarray,
    foreground: np.ndarray,
    palette: list[dict[str, Any]],
    *,
    x0: int,
    y0: int,
    width_mm: float,
    height_mm: float,
    mm_per_px: float,
    config: ProjectConfig,
) -> tuple[list[_RegionJob], dict[str, Any] | None, np.ndarray]:
    """Segment every colour into deterministically identified, geometry-classified regions.

    Also identifies the top dark outline thread (for silhouette borders) and returns
    a mask of micro-highlights that are exempt from cutting holes in underlying fills.
    """

    jobs: list[_RegionJob] = []
    micro_highlight_mask = np.zeros(foreground.shape, dtype=np.uint8)

    # Identify which palette entry is the darkest outline candidate.
    darkest_entry: dict[str, Any] | None = None
    darkest_l = 999.0
    for entry in palette:
        if not entry.get("pixel_count", 0):
            continue
        l_val = _luminance_l(_palette_rgb(entry))
        if l_val < darkest_l:
            darkest_l = l_val
            darkest_entry = entry

    px_area_mm2 = mm_per_px * mm_per_px
    scale_floor = 2.2 if config.width_mm >= 50.0 else 1.2
    min_sew_area_mm2 = max(scale_floor, (config.min_region_px * 0.35) * px_area_mm2)
    min_dark_area_mm2 = max(1.1, min_sew_area_mm2 * 0.5)

    for c_idx, entry in enumerate(palette):
        if not entry.get("pixel_count", 0):
            continue
        rgb = _palette_rgb(entry)
        l_val = _luminance_l(rgb)
        is_dark = (l_val < 28.0) or (entry is darkest_entry and l_val < 42.0)
        mask = foreground & np.all(rgba[:, :, :3] == np.array(rgb, dtype=np.uint8), axis=2)
        if not mask.any():
            continue

        count, labels_cc, stats, centroids = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
        raw_items: list[dict[str, Any]] = []
        for comp_id in range(1, count):
            area_px = int(stats[comp_id, cv2.CC_STAT_AREA])
            area_mm2 = area_px * px_area_mm2
            bx = int(stats[comp_id, cv2.CC_STAT_LEFT])
            by = int(stats[comp_id, cv2.CC_STAT_TOP])
            bw = int(stats[comp_id, cv2.CC_STAT_WIDTH])
            bh = int(stats[comp_id, cv2.CC_STAT_HEIGHT])
            sub_mask = (labels_cc[by : by + bh, bx : bx + bw] == comp_id).astype(np.uint8)
            dist = cv2.distanceTransform(sub_mask, cv2.DIST_L2, 5)
            nz = dist[sub_mask > 0]
            if nz.size == 0:
                continue
            max_w = float(nz.max()) * 2.0 * mm_per_px
            p80_w = float(np.percentile(nz, 80)) * 2.0 * mm_per_px

            is_bright_dot = (l_val >= 82.0) and (0.45 <= area_mm2 <= 10.0) and (max_w >= 0.75)
            area_floor = min_dark_area_mm2 if is_dark else min_sew_area_mm2
            if area_mm2 < area_floor and not is_bright_dot:
                continue

            full_comp = (labels_cc == comp_id).astype(np.uint8)
            cx_mm = (float(centroids[comp_id][0]) - x0) * mm_per_px
            cy_mm = (float(centroids[comp_id][1]) - y0) * mm_per_px
            bbox_mm = (
                round((bx - x0) * mm_per_px, 2),
                round((by - y0) * mm_per_px, 2),
                round((bx + bw - x0) * mm_per_px, 2),
                round((by + bh - y0) * mm_per_px, 2),
            )
            pos_tag, pos_zh = _position_tag(cx_mm, cy_mm, width_mm, height_mm)

            if is_bright_dot:
                role = "micro_highlight"
                z_layer = 3
                micro_highlight_mask |= full_comp
            elif p80_w < 1.05 and max_w < 1.6:
                role = "fine_line"
                z_layer = 4 if is_dark else 2
            elif p80_w < 2.5 and area_mm2 < 55.0:
                role = "narrow_satin"
                z_layer = 4 if is_dark else 2
            elif is_dark:
                role = "wide_satin" if p80_w <= 4.5 else "secondary_fill"
                z_layer = 4
            elif area_mm2 >= 180.0 and max_w >= 4.0:
                role = "base_fill"
                z_layer = 1
            else:
                role = "secondary_fill"
                z_layer = 2

            raw_items.append(
                {
                    "mask": full_comp,
                    "area_mm2": area_mm2,
                    "max_w": max_w,
                    "p80_w": p80_w,
                    "centroid_mm": (cx_mm, cy_mm),
                    "bbox_mm": bbox_mm,
                    "pos_tag": pos_tag,
                    "pos_zh": pos_zh,
                    "role": role,
                    "z_layer": z_layer,
                }
            )

        # Assign deterministic, override-invariant region IDs sorted by (-area, y, x).
        raw_items.sort(key=lambda it: (-round(it["area_mm2"], 2), round(it["centroid_mm"][1], 1), round(it["centroid_mm"][0], 1)))
        c_slug = _slug_code(entry)
        for rank, it in enumerate(raw_items, start=1):
            prefix = "hl" if it["role"] == "micro_highlight" else f"c{c_idx + 1:02d}_{c_slug}"
            rid = f"{prefix}_r{rank:02d}_{it['pos_tag']}"
            loops = extract_region_svg_paths(it["mask"], x0=x0, y0=y0, mm_per_px=mm_per_px)
            jobs.append(
                _RegionJob(
                    region_id=rid,
                    color_index=c_idx,
                    entry=entry,
                    mask=it["mask"],
                    area_mm2=it["area_mm2"],
                    max_width_mm=it["max_w"],
                    p80_width_mm=it["p80_w"],
                    centroid_mm=it["centroid_mm"],
                    bbox_mm=it["bbox_mm"],
                    position_tag=it["pos_tag"],
                    position_zh=it["pos_zh"],
                    role=it["role"],
                    z_layer=it["z_layer"],
                    loops_mm=loops,
                    is_stroke_only=(it["role"] == "fine_line"),
                    stroke_width_mm=max(0.8, min(1.5, it["max_w"])),
                )
            )
    return jobs, darkest_entry, micro_highlight_mask


def _build_fallback_pattern(
    clean_png: Path,
    config: ProjectConfig,
    palette: list[dict[str, Any]],
) -> _CompiledPattern:
    """Compile stage2_clean.png into an engineered, region-addressable PES v6 + SVG bundle."""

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

    mm_per_px = config.width_mm / float(bbox_w)
    width_mm = float(config.width_mm)
    height_mm = bbox_h * mm_per_px
    fabric = FABRIC_PROFILES.get(config.fabric_preset, FABRIC_PROFILES["cotton"])
    max_stitch_mm = float(fabric["max_stitch_mm"])
    target_tatami_len = float(fabric["target_tatami_len_mm"])

    foreground_mm2 = float(foreground.sum()) * mm_per_px * mm_per_px
    base_density_mm = max(0.25, float(config.density_mm) * float(fabric["density_scale"]))
    estimated_fill = (foreground_mm2 / max(0.1, base_density_mm * target_tatami_len)) * 1.35
    if estimated_fill > 22000:
        base_density_mm *= math.sqrt(estimated_fill / 22000.0)
        log.info("engineered digitizer: density relaxed to %.2f mm to stay within stitch budget", base_density_mm)

    if not palette:
        unique_cols = np.unique(rgba[foreground][:, :3], axis=0)
        palette = [
            {
                "rgb": tuple(int(v) for v in c),
                "cluster_hex": f"#{int(c[0]):02X}{int(c[1]):02X}{int(c[2]):02X}",
                "thread_hex": f"#{int(c[0]):02X}{int(c[1]):02X}{int(c[2]):02X}",
                "pixel_count": int(np.all(rgba[:, :, :3] == c, axis=2).sum()),
                "area_pct": 0.0,
            }
            for c in unique_cols
        ]

    jobs, darkest_entry, micro_highlight_mask = _classify_and_plan_regions(
        rgba,
        foreground,
        palette,
        x0=x0,
        y0=y0,
        width_mm=width_mm,
        height_mm=height_mm,
        mm_per_px=mm_per_px,
        config=config,
    )
    if not jobs:
        raise DigitizeError("engineered digitizer found no sewable regions in the quantized image")

    fg_u8 = foreground.astype(np.uint8)
    close_px = max(5, int(round(1.4 / max(mm_per_px, 1e-6))) | 1)
    sil_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (close_px, close_px))
    silhouette_mask = cv2.morphologyEx(fg_u8, cv2.MORPH_CLOSE, sil_kernel, iterations=1)

    # Create explicit editable _RegionJob entries for outer silhouette borders (if active).
    outline_entry = darkest_entry or palette[0]
    border_jobs: list[_RegionJob] = []
    if config.outline_mode != "none" and config.stitch_style != "contour":
        sil_contours = _extract_contours_mm(silhouette_mask, x0=x0, y0=y0, mm_per_px=mm_per_px, min_perimeter_mm=8.0)
        for rank, sil_cnt in enumerate(sil_contours, start=1):
            arr_c = np.asarray(sil_cnt, dtype=np.float64)
            cx_b = float(arr_c[:, 0].mean())
            cy_b = float(arr_c[:, 1].mean())
            b_tag, b_zh = _position_tag(cx_b, cy_b, width_mm, height_mm)
            b_box = (
                round(float(arr_c[:, 0].min()), 2),
                round(float(arr_c[:, 1].min()), 2),
                round(float(arr_c[:, 0].max()), 2),
                round(float(arr_c[:, 1].max()), 2),
            )
            perim_mm = float(sum(math.hypot(sil_cnt[k + 1][0] - sil_cnt[k][0], sil_cnt[k + 1][1] - sil_cnt[k][1]) for k in range(len(sil_cnt) - 1)))
            rid = f"border_r{rank:02d}_{b_tag}"
            sw = 2.3 if config.outline_mode == "satin_border" else (1.2 if config.outline_mode == "triple_run" else 0.7)
            border_jobs.append(
                _RegionJob(
                    region_id=rid,
                    color_index=palette.index(outline_entry) if outline_entry in palette else 0,
                    entry=outline_entry,
                    mask=silhouette_mask,
                    area_mm2=round(perim_mm * sw, 2),
                    max_width_mm=sw,
                    p80_width_mm=sw,
                    centroid_mm=(cx_b, cy_b),
                    bbox_mm=b_box,
                    position_tag=b_tag,
                    position_zh=b_zh,
                    role=config.outline_mode,
                    z_layer=4,
                    loops_mm=[sil_cnt[:-1] if len(sil_cnt) > 2 else sil_cnt],
                    is_stroke_only=True,
                    stroke_width_mm=sw,
                    border_contour_mm=sil_cnt,
                )
            )

    # Group fill/line regions by colour, lifting bright eye catchlights surrounded by dark pixels.
    color_groups: dict[int, list[_RegionJob]] = {}
    for job in jobs:
        color_groups.setdefault(job.color_index, []).append(job)

    def _color_sort_key(c_idx: int) -> tuple[int, float]:
        group = color_groups[c_idx]
        entry = group[0].entry
        l_val = _luminance_l(_palette_rgb(entry))
        is_outline_color = (entry is darkest_entry) and (l_val < 42.0)
        if is_outline_color:
            return (4, -sum(g.area_mm2 for g in group))
        has_base = any(g.z_layer == 1 for g in group)
        return (1 if has_base else 2, -sum(g.area_mm2 for g in group))

    ordered_color_indices = sorted(color_groups.keys(), key=_color_sort_key)

    micro_catchlights: list[_RegionJob] = []
    if len(ordered_color_indices) <= 8:
        for c_idx in list(ordered_color_indices):
            group = color_groups[c_idx]
            lifted: list[_RegionJob] = []
            kept: list[_RegionJob] = []
            for g in group:
                if g.role == "micro_highlight":
                    ring = cv2.dilate(g.mask, np.ones((5, 5), np.uint8), iterations=1) - g.mask
                    nbr_pixels = rgba[(ring > 0) & foreground][:, :3]
                    if len(nbr_pixels) > 0 and float(rgb_to_lab(nbr_pixels.mean(axis=0))[0]) < 35.0:
                        g.z_layer = 5
                        lifted.append(g)
                        continue
                kept.append(g)
            if lifted and kept:
                color_groups[c_idx] = kept
                micro_catchlights.extend(lifted)

    # Build ordered logical layer buckets: each bucket = (entry, layer_tag, z_order, regions, is_border_layer).
    # First assemble standard colour layers + attach silhouette borders to the outline colour (same thread!).
    # Regions with custom thread_hex overrides get split into dedicated colour buckets cleanly!
    layer_buckets: list[dict[str, Any]] = []
    recolored_extras: dict[tuple[int, str], dict[str, Any]] = {}

    for layer_i, c_idx in enumerate(ordered_color_indices):
        entry = color_groups[c_idx][0].entry
        default_angle = LAYER_FILL_ANGLES[layer_i % len(LAYER_FILL_ANGLES)]
        kept_regs: list[_RegionJob] = []
        for reg in color_groups[c_idx]:
            ov = _resolve_region_override(reg.region_id, reg.entry, config)
            if ov and ov.thread_hex:
                new_entry = {
                    **reg.entry,
                    "thread_hex": ov.thread_hex,
                    "cluster_hex": ov.thread_hex,
                    "thread_code": ov.thread_code or reg.entry.get("thread_code") or "CUSTOM",
                    "thread_name": ov.thread_name or f"Custom {ov.thread_hex}",
                }
                z_key = (ov.z_layer or reg.z_layer, ov.thread_hex.upper())
                bucket = recolored_extras.setdefault(
                    z_key,
                    {
                        "entry": new_entry,
                        "default_angle": default_angle,
                        "regions": [],
                        "z_rank": ov.z_layer or reg.z_layer,
                    },
                )
                reg.entry = new_entry
                bucket["regions"].append(reg)
            else:
                kept_regs.append(reg)

        is_outline_layer = entry is outline_entry
        if is_outline_layer and border_jobs:
            for breg in border_jobs:
                ov = _resolve_region_override(breg.region_id, breg.entry, config)
                if ov and ov.thread_hex:
                    new_entry = {
                        **breg.entry,
                        "thread_hex": ov.thread_hex,
                        "cluster_hex": ov.thread_hex,
                        "thread_code": ov.thread_code or "CUSTOM",
                        "thread_name": ov.thread_name or f"Custom {ov.thread_hex}",
                    }
                    z_key = (ov.z_layer or 4, ov.thread_hex.upper())
                    bucket = recolored_extras.setdefault(
                        z_key,
                        {"entry": new_entry, "default_angle": default_angle, "regions": [], "z_rank": ov.z_layer or 4},
                    )
                    breg.entry = new_entry
                    bucket["regions"].append(breg)
                else:
                    kept_regs.append(breg)

        if kept_regs:
            layer_buckets.append(
                {
                    "entry": entry,
                    "default_angle": default_angle,
                    "regions": kept_regs,
                    "z_rank": 4 if is_outline_layer else (1 if any(r.z_layer == 1 for r in kept_regs) else 2),
                }
            )

    if micro_catchlights:
        by_hl: dict[int, list[_RegionJob]] = {}
        for g in micro_catchlights:
            by_hl.setdefault(g.color_index, []).append(g)
        for regs in by_hl.values():
            layer_buckets.append(
                {
                    "entry": regs[0].entry,
                    "default_angle": 45.0,
                    "regions": regs,
                    "z_rank": 5,
                }
            )

    for bucket in recolored_extras.values():
        layer_buckets.append(bucket)

    layer_buckets.sort(key=lambda b: b["z_rank"])

    # Precompute union mask per bucket so earlier layers can underpath under future layers.
    bucket_masks: list[np.ndarray] = []
    for bucket in layer_buckets:
        bm = np.zeros(foreground.shape, dtype=np.uint8)
        for r in bucket["regions"]:
            if r.border_contour_mm is None:
                ov = _resolve_region_override(r.region_id, r.entry, config)
                if ov is None or ov.enabled:
                    bm |= r.mask
        bucket_masks.append(bm)

    def _can_underpath(p_a: PointMM, p_b: PointMM, cover_mask: np.ndarray, max_mm: float = UNDERPATH_MAX_MM) -> bool:
        d = math.hypot(p_b[0] - p_a[0], p_b[1] - p_a[1])
        if d <= SHORT_CONNECT_MM:
            return True
        if d > max_mm:
            return False
        samples = max(4, int(math.ceil(d / 0.6)))
        h_m, w_m = cover_mask.shape
        for k in range(1, samples):
            t = k / float(samples)
            px = int(round((p_a[0] + (p_b[0] - p_a[0]) * t) / mm_per_px + x0))
            py = int(round((p_a[1] + (p_b[1] - p_a[1]) * t) / mm_per_px + y0))
            if not (0 <= py < h_m and 0 <= px < w_m and cover_mask[py, px] > 0):
                return False
        return True

    def mm_to_units(pt: PointMM) -> tuple[int, int]:
        ux = int(round(pt[0] * 10.0 + 10.0))
        uy = int(round((height_mm - pt[1]) * 10.0 + 10.0))
        return ux, uy

    pattern = pe.EmbPattern()
    pattern.metadata("name", "Pet Embroidery")
    pattern.metadata("author", "Pet Embroidery Studio")

    sewing_palette: list[dict[str, Any]] = []
    region_blocks: list[RegionStitchBlock] = []
    svg_layers: list[dict[str, Any]] = []
    regions_catalog: list[dict[str, Any]] = []

    processed_thread = False
    global_stitch_counter = 0
    cursor_mm: PointMM | None = None
    cursor_u: tuple[int, int] | None = None

    for b_idx, bucket in enumerate(layer_buckets):
        entry = bucket["entry"]
        default_angle = float(bucket["default_angle"])
        cover_mask = bucket_masks[b_idx].copy()
        for future_j in range(b_idx + 1, len(bucket_masks)):
            cover_mask |= bucket_masks[future_j]
        cover_mask = cv2.dilate(cover_mask, np.ones((3, 3), np.uint8), iterations=1) & fg_u8

        # Order interior regions by greedy nearest-neighbour, keeping borders LAST within the layer.
        non_border = [r for r in bucket["regions"] if r.border_contour_mm is None]
        borders_in_bucket = [r for r in bucket["regions"] if r.border_contour_mm is not None]
        ordered_regs: list[_RegionJob] = []
        ref_pt = cursor_mm or (0.0, 0.0)
        rem = list(non_border)
        while rem:
            best_k = min(
                range(len(rem)),
                key=lambda k: math.hypot(rem[k].centroid_mm[0] - ref_pt[0], rem[k].centroid_mm[1] - ref_pt[1]),
            )
            chosen_reg = rem.pop(best_k)
            ordered_regs.append(chosen_reg)
            ref_pt = chosen_reg.centroid_mm
        ordered_regs.extend(borders_in_bucket)

        # Compile each region's raw mm paths individually so we preserve 1:1 region boundaries!
        compiled_regs: list[dict[str, Any]] = []
        roles_used: set[str] = set()

        for reg in ordered_regs:
            ov = _resolve_region_override(reg.region_id, entry, config)
            enabled = True if ov is None else bool(ov.enabled)
            eff_angle = float(ov.angle_deg) if (ov and ov.angle_deg is not None) else (45.0 if reg.role == "micro_highlight" else default_angle)
            eff_density = float(ov.density_mm) if (ov and ov.density_mm is not None) else base_density_mm
            eff_pull = float(ov.pull_comp_mm) if (ov and ov.pull_comp_mm is not None) else float(config.pull_comp_mm)
            eff_style = (ov.stitch_style if (ov and ov.stitch_style is not None) else config.stitch_style)
            eff_underlay = (ov.underlay if (ov and ov.underlay is not None) else config.underlay)
            reg_cfg = config.model_copy(
                update={
                    "density_mm": eff_density,
                    "pull_comp_mm": eff_pull,
                    "stitch_style": eff_style,
                    "underlay": eff_underlay,
                }
            )

            reg_paths: list[list[PointMM]] = []
            if enabled:
                roles_used.add(reg.role)
                if reg.border_contour_mm is not None:
                    sil_cnt = reg.border_contour_mm
                    if reg.role == "satin_border":
                        reg_paths.extend(
                            _satin_column_along_contour(
                                sil_cnt,
                                width_mm=2.3,
                                spacing_mm=max(0.38, min(0.50, eff_density)),
                                pull_comp_mm=eff_pull,
                                max_stitch_mm=max_stitch_mm,
                                include_underlay=(eff_underlay != "none"),
                            )
                        )
                    elif reg.role == "triple_run":
                        reg_paths.append(_bean_run_points(_resample_polyline_mm(sil_cnt, 2.0, closed=True)))
                    else:
                        reg_paths.append(_resample_polyline_mm(sil_cnt, 2.0, closed=True))
                else:
                    comp_mask = reg.mask
                    if reg.role in ("base_fill", "secondary_fill", "wide_satin") and micro_highlight_mask.any():
                        dil_c = cv2.dilate(comp_mask, np.ones((3, 3), np.uint8), iterations=1)
                        touching_micro = (dil_c > 0) & (micro_highlight_mask > 0)
                        if touching_micro.any():
                            _, m_lbl = cv2.connectedComponents(micro_highlight_mask, connectivity=8)
                            for tid in set(np.unique(m_lbl[touching_micro]).tolist()) - {0}:
                                comp_mask = comp_mask | (m_lbl == tid).astype(np.uint8)

                    if reg.role not in ("fine_line", "micro_highlight") and eff_style != "contour":
                        comp_mask = _directional_pull_comp_mask(
                            comp_mask,
                            angle_deg=eff_angle,
                            pull_comp_mm=eff_pull,
                            mm_per_px=mm_per_px,
                            clip_mask=fg_u8,
                        )

                    if eff_style == "contour":
                        for cnt in _extract_contours_mm(comp_mask, x0=x0, y0=y0, mm_per_px=mm_per_px, min_perimeter_mm=2.0):
                            if config.outline_mode == "satin_border":
                                reg_paths.extend(
                                    _satin_column_along_contour(
                                        cnt,
                                        width_mm=2.0,
                                        spacing_mm=eff_density,
                                        pull_comp_mm=eff_pull,
                                        max_stitch_mm=max_stitch_mm,
                                        include_underlay=(eff_underlay != "none"),
                                    )
                                )
                            elif config.outline_mode == "triple_run":
                                reg_paths.append(_bean_run_points(_resample_polyline_mm(cnt, 2.0, closed=True)))
                            else:
                                reg_paths.append(_resample_polyline_mm(cnt, 2.0, closed=True))
                    elif eff_style == "centre_line":
                        ys_c, xs_c = np.where(comp_mask > 0)
                        if len(ys_c):
                            row_y = float(ys_c.mean())
                            line_pts = [
                                ((float(xs_c.min()) - x0) * mm_per_px, (row_y - y0) * mm_per_px),
                                ((float(xs_c.max()) - x0) * mm_per_px, (row_y - y0) * mm_per_px),
                            ]
                            reg_paths.append(_resample_polyline_mm(line_pts, 2.2, closed=False))
                    elif eff_style == "cross_stitch":
                        reg_paths.extend(
                            _cross_stitch_paths(comp_mask, x0=x0, y0=y0, mm_per_px=mm_per_px, cell_mm=max(1.8, eff_density * 3.5))
                        )
                    elif eff_style == "ripple":
                        erode_step = max(1, int(round(eff_density / max(mm_per_px, 1e-6))))
                        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * erode_step + 1, 2 * erode_step + 1))
                        ripple = comp_mask.copy()
                        for _ in range(14):
                            if not ripple.any():
                                break
                            for cnt in _extract_contours_mm(ripple, x0=x0, y0=y0, mm_per_px=mm_per_px, min_perimeter_mm=2.0):
                                reg_paths.append(_resample_polyline_mm(cnt, 2.2, closed=True))
                            ripple = cv2.erode(ripple, kernel)
                    elif reg.role == "fine_line":
                        reg_paths.extend(_fine_line_paths(comp_mask, x0=x0, y0=y0, mm_per_px=mm_per_px, bean=True))
                    elif reg.role == "micro_highlight":
                        reg_paths.extend(
                            _tatami_fill_paths(
                                comp_mask,
                                x0=x0,
                                y0=y0,
                                mm_per_px=mm_per_px,
                                angle_deg=eff_angle,
                                density_mm=min(0.40, eff_density),
                                stitch_len_mm=2.5,
                                stagger_offset=0.0,
                                start_hint_mm=cursor_mm,
                            )
                        )
                    else:
                        underlay_paths = _generate_underlay_paths(
                            comp_mask,
                            x0=x0,
                            y0=y0,
                            mm_per_px=mm_per_px,
                            fill_angle_deg=eff_angle,
                            area_mm2=reg.area_mm2,
                            p80_width_mm=reg.p80_width_mm,
                            config=reg_cfg,
                            fabric=fabric,
                        )
                        reg_paths.extend(underlay_paths)
                        ul_end = underlay_paths[-1][-1] if (underlay_paths and underlay_paths[-1]) else cursor_mm
                        meander_scale = 1.45 if eff_style == "meander" else 1.0
                        reg_paths.extend(
                            _tatami_fill_paths(
                                comp_mask,
                                x0=x0,
                                y0=y0,
                                mm_per_px=mm_per_px,
                                angle_deg=eff_angle,
                                density_mm=eff_density * meander_scale,
                                stitch_len_mm=target_tatami_len,
                                stagger_offset=0.25,
                                start_hint_mm=ul_end,
                            )
                        )

            # Sanitize paths within this region (preserving intra-region continuity).
            sanitized_reg_paths: list[list[PointMM]] = []
            for p in reg_paths:
                cp = _sanitize_polyline_mm(p, max_stitch_mm=max_stitch_mm)
                if len(cp) >= 2:
                    if sanitized_reg_paths and _can_underpath(sanitized_reg_paths[-1][-1], cp[0], cover_mask):
                        d_in = math.hypot(cp[0][0] - sanitized_reg_paths[-1][-1][0], cp[0][1] - sanitized_reg_paths[-1][-1][1])
                        if d_in > 3.0:
                            bridge = _resample_polyline_mm([sanitized_reg_paths[-1][-1], cp[0]], 2.8, closed=False)
                            sanitized_reg_paths[-1].extend(bridge[1:])
                        sanitized_reg_paths[-1].extend(cp)
                        sanitized_reg_paths[-1] = _sanitize_polyline_mm(sanitized_reg_paths[-1], max_stitch_mm=max_stitch_mm)
                    else:
                        sanitized_reg_paths.append(cp)

            if sanitized_reg_paths and sanitized_reg_paths[-1]:
                cursor_mm = sanitized_reg_paths[-1][-1]

            compiled_regs.append(
                {
                    "reg": reg,
                    "enabled": enabled,
                    "angle_deg": round(eff_angle, 1),
                    "density_mm": round(eff_density, 3),
                    "pull_comp_mm": round(eff_pull, 3),
                    "stitch_style": eff_style,
                    "underlay": eff_underlay,
                    "paths": sanitized_reg_paths,
                    "overridden": ov is not None,
                }
            )

        # Skip emitting a PES colour block if every region in this layer was disabled/empty,
        # but still write the layer into SVG & regions catalog so disabled parts stay editable!
        has_any_stitches = any(item["paths"] for item in compiled_regs)
        thread_idx = len(sewing_palette)
        layer_num = len(svg_layers) + 1
        t_code = str(entry.get("thread_code") or "-")
        t_name = str(entry.get("thread_name") or "")
        t_hex = str(entry.get("thread_hex") or entry.get("cluster_hex") or "#333333")
        layer_id = f"layer_{layer_num:02d}_{_slug_code(entry)}"
        layer_label = f"{layer_num:02d} · {t_code} {t_name} ({', '.join(sorted(roles_used)) or 'disabled'})".strip()

        if has_any_stitches:
            pattern.add_thread(_make_emb_thread(entry, config.thread_brand))
            if processed_thread:
                pattern.color_change()
                cursor_u = None
            processed_thread = True

        block_stitches = 0
        svg_layer_regions: list[dict[str, Any]] = []
        active_items = [item for item in compiled_regs if item["paths"]]

        for item in compiled_regs:
            reg: _RegionJob = item["reg"]
            reg_paths = item["paths"]
            reg_stitch_start = global_stitch_counter
            reg_stitch_count = 0
            reg_runs_u: list[list[tuple[int, int]]] = []
            reg_travel_from: tuple[int, int] | None = cursor_u

            if reg_paths:
                active_pos = active_items.index(item)
                for p_idx, path in enumerate(reg_paths):
                    start_u = mm_to_units(path[0])
                    need_jump = True
                    use_underpath = False

                    if cursor_u is not None:
                        prev_mm = ((cursor_u[0] - 10.0) / 10.0, height_mm - (cursor_u[1] - 10.0) / 10.0)
                        dist_mm = math.hypot(start_u[0] - cursor_u[0], start_u[1] - cursor_u[1]) / 10.0
                        if dist_mm <= SHORT_CONNECT_MM:
                            need_jump = False
                        elif _can_underpath(prev_mm, path[0], cover_mask):
                            need_jump = False
                            use_underpath = True

                    current_run_u: list[tuple[int, int]] = []

                    if need_jump:
                        if cursor_u is not None:
                            pattern.trim()
                        pattern.move_abs(*start_u)
                        pattern.stitch_abs(*start_u)
                        current_run_u.append(start_u)
                        block_stitches += 1
                        reg_stitch_count += 1
                        global_stitch_counter += 1
                        last_emitted_u = start_u
                        for tp in _tack_points(path[0], path[1]):
                            tu = mm_to_units(tp)
                            if math.hypot(tu[0] - last_emitted_u[0], tu[1] - last_emitted_u[1]) >= MIN_PEC_UNITS:
                                pattern.stitch_abs(*tu)
                                current_run_u.append(tu)
                                last_emitted_u = tu
                                block_stitches += 1
                                reg_stitch_count += 1
                                global_stitch_counter += 1
                    else:
                        assert cursor_u is not None
                        last_emitted_u = cursor_u
                        if use_underpath:
                            prev_mm = ((cursor_u[0] - 10.0) / 10.0, height_mm - (cursor_u[1] - 10.0) / 10.0)
                            bridge = _sanitize_polyline_mm(
                                _resample_polyline_mm([prev_mm, path[0]], 2.8, closed=False),
                                max_stitch_mm=max_stitch_mm,
                            )
                            for bpt in bridge[1:]:
                                bu = mm_to_units(bpt)
                                if math.hypot(bu[0] - last_emitted_u[0], bu[1] - last_emitted_u[1]) >= MIN_PEC_UNITS:
                                    pattern.stitch_abs(*bu)
                                    last_emitted_u = bu
                                    block_stitches += 1
                                    global_stitch_counter += 1
                        if math.hypot(start_u[0] - last_emitted_u[0], start_u[1] - last_emitted_u[1]) >= MIN_PEC_UNITS:
                            pattern.stitch_abs(*start_u)
                            last_emitted_u = start_u
                            block_stitches += 1
                            reg_stitch_count += 1
                            global_stitch_counter += 1
                        current_run_u.append(last_emitted_u)

                    for pt in path[1:]:
                        u = mm_to_units(pt)
                        if math.hypot(u[0] - last_emitted_u[0], u[1] - last_emitted_u[1]) >= MIN_PEC_UNITS:
                            pattern.stitch_abs(*u)
                            current_run_u.append(u)
                            last_emitted_u = u
                            block_stitches += 1
                            reg_stitch_count += 1
                            global_stitch_counter += 1

                    # Check whether the next sew path (in this region or the next active region in this layer) needs trim.
                    next_start_pt: PointMM | None = None
                    if p_idx + 1 < len(reg_paths):
                        next_start_pt = reg_paths[p_idx + 1][0]
                    elif active_pos + 1 < len(active_items):
                        next_start_pt = active_items[active_pos + 1]["paths"][0][0]

                    next_requires_trim = True
                    if next_start_pt is not None:
                        cur_mm = ((last_emitted_u[0] - 10.0) / 10.0, height_mm - (last_emitted_u[1] - 10.0) / 10.0)
                        if _can_underpath(cur_mm, next_start_pt, cover_mask):
                            next_requires_trim = False

                    if next_requires_trim and len(path) >= 2:
                        for lp in _lock_points(path[-2], path[-1]):
                            lu = mm_to_units(lp)
                            if math.hypot(lu[0] - last_emitted_u[0], lu[1] - last_emitted_u[1]) >= MIN_PEC_UNITS:
                                pattern.stitch_abs(*lu)
                                current_run_u.append(lu)
                                last_emitted_u = lu
                                block_stitches += 1
                                reg_stitch_count += 1
                                global_stitch_counter += 1

                    if len(current_run_u) >= 2:
                        reg_runs_u.append(current_run_u)
                    cursor_u = last_emitted_u

                if reg_runs_u:
                    region_blocks.append(
                        RegionStitchBlock(
                            region_id=reg.region_id,
                            color_index=thread_idx,
                            role=reg.role,
                            z_layer=reg.z_layer,
                            stitch_runs=reg_runs_u,
                            travel_from=reg_travel_from,
                            stitch_start_index=reg_stitch_start,
                            stitch_end_index=global_stitch_counter,
                        )
                    )

            role_zh = ROLE_LABELS_ZH.get(reg.role, reg.role)
            reg_label = f"{reg.region_id} · {t_code} {t_name} · {reg.position_zh}{role_zh} ({reg.area_mm2:.1f}mm²)"
            reg_meta = {
                "region_id": reg.region_id,
                "layer_id": layer_id,
                "label": reg_label,
                "position_tag": reg.position_tag,
                "position_zh": reg.position_zh,
                "role": reg.role,
                "role_zh": role_zh,
                "z_layer": reg.z_layer,
                "thread_code": entry.get("thread_code"),
                "thread_name": entry.get("thread_name"),
                "thread_hex": t_hex,
                "thread_brand": config.thread_brand,
                "bbox_mm": list(reg.bbox_mm),
                "centroid_mm": [round(reg.centroid_mm[0], 2), round(reg.centroid_mm[1], 2)],
                "area_mm2": round(reg.area_mm2, 2),
                "max_width_mm": round(reg.max_width_mm, 2),
                "angle_deg": item["angle_deg"],
                "density_mm": item["density_mm"],
                "pull_comp_mm": item["pull_comp_mm"],
                "stitch_style": item["stitch_style"],
                "underlay": item["underlay"],
                "enabled": item["enabled"],
                "overridden": item["overridden"],
                "stitch_count": reg_stitch_count,
                "stitch_start": reg_stitch_start,
                "stitch_end": global_stitch_counter,
                "top_thread_m": round(reg_stitch_count / 1000.0 * 5.0, 2),
                "bobbin_thread_m": round(reg_stitch_count / 1000.0 * 3.0, 2),
            }
            regions_catalog.append(reg_meta)
            svg_layer_regions.append(
                {
                    **reg_meta,
                    "loops_mm": reg.loops_mm,
                    "is_stroke_only": reg.is_stroke_only,
                    "stroke_width_mm": reg.stroke_width_mm,
                }
            )

        svg_layers.append(
            {
                "layer_id": layer_id,
                "label": layer_label,
                "thread_code": t_code,
                "thread_name": t_name,
                "thread_hex": t_hex,
                "thread_brand": config.thread_brand,
                "z_order": layer_num,
                "regions": svg_layer_regions,
            }
        )

        if has_any_stitches:
            sewing_palette.append(
                {
                    **entry,
                    "layer_id": layer_id,
                    "role": ", ".join(sorted(roles_used)),
                    "region_count": sum(1 for item in compiled_regs if item["paths"]),
                    "stitch_count": block_stitches,
                    "top_thread_m": round(block_stitches / 1000.0 * 5.0, 2),
                    "bobbin_thread_m": round(block_stitches / 1000.0 * 3.0, 2),
                }
            )

    pattern.end()
    if not processed_thread:
        raise DigitizeError("engineered digitizer produced no stitches (check region_overrides or image)")
    return _CompiledPattern(
        pattern=pattern,
        sewing_palette=sewing_palette,
        region_blocks=region_blocks,
        svg_layers=svg_layers,
        regions_catalog=regions_catalog,
        width_mm=width_mm,
        height_mm=height_mm,
    )


def _write_single_format(
    pattern: pe.EmbPattern,
    path: Path,
    fmt: str,
    region_blocks: Sequence[RegionStitchBlock] | None = None,
) -> None:
    fmt = fmt.lower()
    if fmt == "pes":
        write_pes_v6_structured(pattern, path, region_blocks=region_blocks)
    else:
        pattern.write(str(path))


def _write_formats(
    pattern: pe.EmbPattern,
    out_dir: Path,
    formats: Sequence[str],
    region_blocks: Sequence[RegionStitchBlock] | None = None,
) -> dict[str, Path]:
    written: dict[str, Path] = {}
    for fmt in formats:
        fmt = fmt.lower()
        if fmt not in SUPPORTED_FORMATS:
            continue
        path = out_dir / f"design.{fmt}"
        _write_single_format(pattern, path, fmt, region_blocks=region_blocks)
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
    fmt = target.suffix.lstrip(".").lower()
    _write_single_format(pattern, target, fmt)
    if not target.exists() or target.stat().st_size < 32:
        raise DigitizeError(f"cannot write stitch format {target.suffix}")
    return target


# ---------------------------------------------------------------------------
# Reverse-decoded stitch preview rendering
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


def _hex_to_rgba(hex_color: str, alpha: int = 255, scale: float = 1.0) -> tuple[int, int, int, int]:
    raw = (hex_color or "#444444").strip().lstrip("#")
    if len(raw) == 3:
        raw = "".join(c * 2 for c in raw)
    try:
        r = min(255, max(0, int(round(int(raw[0:2], 16) * scale))))
        g = min(255, max(0, int(round(int(raw[2:4], 16) * scale))))
        b = min(255, max(0, int(round(int(raw[4:6], 16) * scale))))
    except Exception:  # noqa: BLE001
        r, g, b = 68, 68, 68
    return (r, g, b, alpha)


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

    # Render realistic thread thickness proportional to physical scale (~0.35 mm thread width).
    thread_w = max(2, min(5, int(round(0.32 * 10.0 * scale))))
    shadow_w = thread_w + 2

    color_index = 0
    previous: tuple[float, float] | None = None
    previous_was_stitch = False
    for stitch in stitches:
        x, y, command = float(stitch[0]), float(stitch[1]), int(stitch[2])
        point = to_px(x, y)
        if command == pe.STITCH:
            if previous is not None and previous_was_stitch:
                col_hex = colors[color_index % len(colors)]
                # Subtle drop shadow + main thread body + specular sheen along stitch axis.
                draw.line([previous, point], fill=_hex_to_rgba(col_hex, alpha=110, scale=0.45), width=shadow_w)
                draw.line([previous, point], fill=_hex_to_rgba(col_hex, alpha=250, scale=1.0), width=thread_w)
                mid = ((previous[0] + point[0]) * 0.5, (previous[1] + point[1]) * 0.5)
                q1 = (previous[0] * 0.75 + point[0] * 0.25, previous[1] * 0.75 + point[1] * 0.25)
                q3 = (previous[0] * 0.25 + point[0] * 0.75, previous[1] * 0.25 + point[1] * 0.75)
                draw.line([q1, mid, q3], fill=_hex_to_rgba(col_hex, alpha=95, scale=1.28), width=1)
            previous = point
            previous_was_stitch = True
        elif command == pe.JUMP:
            if previous is not None and math.dist(previous, point) > 6.0:
                _dashed_line(draw, previous, point, fill=(186, 72, 48, 165), width=1)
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
# Physical Linter (5-point engineering checklist)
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

    pes_version = ""
    pes_sections = 0
    if stitch_path.suffix.lower() == ".pes":
        try:
            pes_struct = inspect_pes_v6_structure(stitch_path)
            pes_version = str(pes_struct.get("version") or "")
            pes_sections = int(pes_struct.get("csewseg_sections") or 0)
        except Exception:  # noqa: BLE001
            pes_version = ""
            pes_sections = 0

    stitches = list(pattern.stitches)
    stitch_count = 0
    jump_count = 0
    color_changes = 0
    trim_count = 0

    micro_stitch_count = 0   # < 0.5 mm (needle shredding risk)
    short_stitch_count = 0   # < 1.0 mm
    long_stitch_count = 0    # > 7.0 mm (snagging risk)
    very_long_count = 0      # > 12.1 mm (hardware jump threshold)
    max_stitch_mm = 0.0
    seg_count = 0

    per_color_stitches: list[int] = [0]
    prev_xy: tuple[float, float] | None = None
    prev_was_stitch = False
    stitch_xs: list[float] = []
    stitch_ys: list[float] = []

    for x, y, cmd in stitches:
        fx, fy, c = float(x), float(y), int(cmd)
        if c == pe.STITCH:
            stitch_count += 1
            per_color_stitches[-1] += 1
            stitch_xs.append(fx)
            stitch_ys.append(fy)
            if prev_xy is not None and prev_was_stitch:
                d_mm = math.hypot(fx - prev_xy[0], fy - prev_xy[1]) / 10.0
                seg_count += 1
                if d_mm > max_stitch_mm:
                    max_stitch_mm = d_mm
                if d_mm < 0.5 - 1e-6:
                    micro_stitch_count += 1
                if d_mm < 1.0 - 1e-6:
                    short_stitch_count += 1
                if d_mm > 7.0 + 1e-6:
                    long_stitch_count += 1
                if d_mm > 12.1 + 1e-6:
                    very_long_count += 1
            prev_xy = (fx, fy)
            prev_was_stitch = True
        elif c == pe.JUMP:
            # Count genuine travel jumps (> 1.0 mm) rather than zero-delta PEC setup tokens.
            if prev_xy is not None and math.hypot(fx - prev_xy[0], fy - prev_xy[1]) / 10.0 > 1.0:
                jump_count += 1
            prev_xy = (fx, fy)
            prev_was_stitch = False
        elif c == pe.TRIM:
            trim_count += 1
            prev_was_stitch = False
        elif c == pe.COLOR_CHANGE:
            color_changes += 1
            per_color_stitches.append(0)
            prev_was_stitch = False
        elif c == pe.END:
            break

    bounds = pattern.bounds()
    if bounds and bounds[0] is not None:
        width_mm = round((float(bounds[2]) - float(bounds[0])) / 10.0, 2)
        height_mm = round((float(bounds[3]) - float(bounds[1])) / 10.0, 2)
    else:
        width_mm = height_mm = 0.0

    # Local 2x2 mm density hotspot heatmap check.
    max_density_4mm2 = 0
    if stitch_xs and bounds and bounds[0] is not None:
        gx = np.floor((np.asarray(stitch_xs) - float(bounds[0])) / 20.0).astype(np.int32)
        gy = np.floor((np.asarray(stitch_ys) - float(bounds[1])) / 20.0).astype(np.int32)
        if gx.size and gy.size:
            grid = np.zeros((int(gy.max()) + 1, int(gx.max()) + 1), dtype=np.int32)
            np.add.at(grid, (gy, gx), 1)
            max_density_4mm2 = int(grid.max())

    thread_colors = len(pattern.threadlist) or (color_changes + 1 if stitches else 0)
    # Madeira thread consumption model: ~5 m top thread + ~3 m bobbin per 1,000 stitches.
    top_thread_m = round(stitch_count / 1000.0 * 5.0, 2)
    bobbin_thread_m = round(stitch_count / 1000.0 * 3.0, 2)
    # Home single-needle (600 spm, 0.25 min/color change) vs Commercial multi-needle (850 spm, 0.15 min/change).
    est_home = round(stitch_count / 600.0 + color_changes * 0.25 + jump_count / 250.0, 1)
    est_comm = round(stitch_count / 850.0 + color_changes * 0.15 + jump_count / 350.0, 1)
    estimated_minutes = est_home

    hoop_w, hoop_h = config.hoop_size
    warnings: list[LinterWarning] = []
    if width_mm > hoop_w + 0.01 or height_mm > hoop_h + 0.01:
        warnings.append(
            LinterWarning(
                code="hoop_overflow",
                severity="error",
                message=f"设计尺寸 {width_mm} × {height_mm} mm，超过 {config.hoop_size_mm} mm 绣框。",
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
    if micro_stitch_count > max(30, int(seg_count * 0.01)):
        warnings.append(
            LinterWarning(
                code="micro_stitches",
                severity="warning",
                message=f"检测到 {micro_stitch_count} 针小于 0.5 mm 的微短针，存在同孔反复穿刺与断线风险。",
                suggestion="提高 min_region_px 或增大 density_mm，避免极细锯齿区域。",
            )
        )
    if very_long_count > 0:
        warnings.append(
            LinterWarning(
                code="long_stitches",
                severity="error",
                message=f"检测到 {very_long_count} 针超过 12.1 mm（最长 {max_stitch_mm:.1f} mm）的超长浮线。",
                suggestion="启用自动拆针（Auto Split）或改用 Tatami 填充。",
            )
        )
    elif long_stitch_count > 0:
        warnings.append(
            LinterWarning(
                code="long_stitches",
                severity="warning",
                message=f"检测到 {long_stitch_count} 针超过 7.0 mm（最长 {max_stitch_mm:.1f} mm）的宽幅浮线，穿戴易勾丝。",
                suggestion="对宽于 7.0 mm 的区域启用 Auto Split 或转为 Tatami 填充。",
            )
        )
    if max_density_4mm2 > 45:
        warnings.append(
            LinterWarning(
                code="density_hotspot",
                severity="warning",
                message=f"局部 2×2 mm 区域最高聚集 {max_density_4mm2} 针，可能偏硬或卡针。",
                suggestion="增大 density_mm、减少叠层轮廓或关闭多余底线。",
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
        trim_count=trim_count,
        width_mm=width_mm,
        height_mm=height_mm,
        estimated_minutes=estimated_minutes,
        estimated_minutes_home=est_home,
        estimated_minutes_commercial=est_comm,
        thread_colors=thread_colors,
        engine=engine,
        pes_version=pes_version,
        micro_stitch_count=micro_stitch_count,
        short_stitch_count=short_stitch_count,
        long_stitch_count=long_stitch_count,
        max_stitch_mm=round(max_stitch_mm, 2),
        max_density_per_4mm2=max_density_4mm2,
        top_thread_m=top_thread_m,
        bobbin_thread_m=bobbin_thread_m,
        pes_sections=pes_sections,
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
        "estimated_minutes_home": est_home,
        "estimated_minutes_commercial": est_comm,
        "thread_colors": thread_colors,
        "engine": engine,
        "pes_version": pes_version,
        "pes_sections": pes_sections,
        "micro_stitch_count": micro_stitch_count,
        "short_stitch_count": short_stitch_count,
        "long_stitch_count": long_stitch_count,
        "max_stitch_mm": round(max_stitch_mm, 2),
        "max_density_per_4mm2": max_density_4mm2,
        "top_thread_m": top_thread_m,
        "bobbin_thread_m": bobbin_thread_m,
        "per_color_stitches": per_color_stitches,
        "commands": len(stitches),
    }
    return report, stats


# ---------------------------------------------------------------------------
# Worksheet (aligned to actual sewing order + thread consumption + compatibility)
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
    regions: list[dict[str, Any]] | None = None,
) -> tuple[Path, Path]:
    regions_list = list(regions or [])
    payload = {
        "project_id": project_id,
        "revision_id": revision_id,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "config": config.model_dump(),
        "threads": palette,
        "linter": linter.model_dump(),
        "stats": stats,
        "files": file_names,
        "regions_count": len(regions_list),
        "regions": regions_list,
    }
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    preview_b64 = base64.b64encode(preview_path.read_bytes()).decode("ascii") if preview_path.exists() else ""
    per_color_counts = stats.get("per_color_stitches") or []
    thread_rows = ""
    for index, item in enumerate(palette):
        st_count = item.get("stitch_count")
        if st_count is None and index < len(per_color_counts):
            st_count = per_color_counts[index]
        st_count = int(st_count or 0)
        top_m = item.get("top_thread_m", round(st_count / 1000.0 * 5.0, 2))
        bob_m = item.get("bobbin_thread_m", round(st_count / 1000.0 * 3.0, 2))
        role = item.get("role") or "-"
        reg_cnt = item.get("region_count")
        reg_str = f"{reg_cnt} 块" if reg_cnt is not None else "-"
        name = item.get("thread_name") or ""
        code = str(item.get("thread_code") or "-")
        label = f"{code} {name}".strip()
        thread_rows += (
            f"<tr><td>{index + 1}</td>"
            f"<td>{html.escape(label)}</td>"
            f"<td><span class='swatch' style='background:{html.escape(str(item.get('thread_hex') or '#999'))}'></span>"
            f"{html.escape(str(item.get('thread_hex') or ''))}</td>"
            f"<td>{reg_str}</td>"
            f"<td>{st_count}</td>"
            f"<td>{top_m}m / {bob_m}m</td>"
            f"<td>{html.escape(str(role))}</td></tr>"
        )

    # Top regions table for direct operator selection / region_overrides editing.
    top_regions = sorted(regions_list, key=lambda r: (not r.get("enabled", True), -int(r.get("stitch_count", 0))))[:30]
    region_rows = ""
    for r in top_regions:
        status_txt = "启用" if r.get("enabled", True) else "已禁用"
        region_rows += (
            f"<tr><td><code>{html.escape(str(r.get('region_id', '')))}</code></td>"
            f"<td><span class='swatch' style='background:{html.escape(str(r.get('thread_hex') or '#999'))}'></span>"
            f"{html.escape(str(r.get('thread_code') or '-'))}</td>"
            f"<td>{html.escape(str(r.get('position_zh') or '-'))}</td>"
            f"<td>{html.escape(str(r.get('role_zh') or r.get('role') or '-'))}</td>"
            f"<td>{r.get('area_mm2', 0)} mm²</td>"
            f"<td>{r.get('angle_deg', 0)}° / {r.get('density_mm', 0)}mm</td>"
            f"<td>{r.get('stitch_count', 0)}</td>"
            f"<td>{status_txt}</td></tr>"
        )
    regions_section_html = ""
    if region_rows:
        more_note = f"（共 {len(regions_list)} 个可独立选改区域，此处列前 {len(top_regions)} 大块，完整列表见 regions.json）" if len(regions_list) > len(top_regions) else f"（共 {len(regions_list)} 个可独立选改区域）"
        regions_section_html = (
            f"<h2>分色分块区域索引 {html.escape(more_note)}</h2>"
            "<p class='sub'>可在 Inkscape + Ink/Stitch 中打开 <code>design_editable.svg</code> 逐层逐块点选编辑矢量节点，"
            "或在 MCP / API 修订时通过 <code>region_overrides</code> 按下方 <code>region_id</code> 单独开关、改角、调密或改色。</p>"
            "<table><thead><tr><th>区域 ID</th><th>色号</th><th>方位</th><th>部位针法</th><th>面积</th><th>角度 / 行距</th><th>针数</th><th>状态</th></tr></thead>"
            f"<tbody>{region_rows}</tbody></table>"
        )

    warning_html = "".join(
        f"<li class='{html.escape(warning.severity)}'><b>{html.escape(warning.code)}</b> - "
        f"{html.escape(warning.message)}<br><small>{html.escape(warning.suggestion)}</small></li>"
        for warning in linter.warnings
    ) or "<li class='ok'>没有质检警告，各项物理指标达标，可以上机试针。</li>"

    metrics = linter.metrics
    fabric_zh = FABRIC_PROFILES.get(config.fabric_preset, {}).get("label_zh", config.fabric_preset)
    files_html = "".join(f"<li>{html.escape(name)}</li>" for name in file_names)
    engine_name = str(stats.get("engine", "unknown"))
    pes_ver = metrics.pes_version or "PES/PEC"
    hybrid_note = (
        "文件尾部已内嵌 ZZSVG001（gzip + CRC32）可编辑矢量载荷，支持 Hybrid PES 单文件回溯编辑；"
        if stats.get("hybrid_pes")
        else ""
    )
    compat_note = (
        f"格式与可编辑性标注：本文件由 {engine_name} 生成，封装为 {pes_ver}（含扩展 RGB 线色表、"
        f"{metrics.pes_sections} 个分区域 CSewSeg 针迹段及 PEC 机台执行段），可直接拷贝至 Brother / Babylock 机台或 PE-DESIGN NEXT 打开；"
        f"{hybrid_note}"
        "同步配套输出分层矢量工程文件 design_editable.svg（原生兼容 Inkscape + Ink/Stitch / Illustrator / Wilcom）及结构化区域清单 regions.json，支持逐色逐块二次精修。"
    )

    document = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>刺绣生产工单 - {html.escape(revision_id)}</title>
<style>
  :root {{ --ink:#2c261f; --muted:#7a6a58; --line:#d9cbb6; --paper:#fbf7ef; --accent:#a3542c; }}
  * {{ box-sizing: border-box; }}
  body {{ margin:0; background:#e9dfcf; color:var(--ink); font:14px/1.55 "Segoe UI", system-ui, sans-serif; }}
  main {{ max-width: 960px; margin: 24px auto; background: var(--paper); padding: 36px 44px; box-shadow: 0 12px 40px #0002; }}
  h1 {{ font-size: 24px; margin: 0 0 2px; letter-spacing: .02em; }}
  h2 {{ font-size: 15px; text-transform: uppercase; letter-spacing: .12em; color: var(--accent); margin: 24px 0 8px; }}
  .sub {{ color: var(--muted); margin-bottom: 18px; }}
  .grid {{ display:grid; grid-template-columns: 1.05fr .95fr; gap: 26px; align-items:start; }}
  img {{ width:100%; border:1px solid var(--line); border-radius:6px; background:#fff; }}
  table {{ width:100%; border-collapse: collapse; font-size:13px; }}
  th, td {{ text-align:left; padding:7px 6px; border-bottom:1px solid var(--line); }}
  th {{ color:var(--muted); font-weight:600; }}
  .swatch {{ display:inline-block; width:13px; height:13px; border-radius:50%; border:1px solid #0003; margin-right:6px; vertical-align:-2px; }}
  ul.warnings {{ list-style:none; padding:0; margin:0; }}
  ul.warnings li {{ padding:8px 10px; border-left:3px solid #b07d3a; background:#f6eddc; margin-bottom:6px; }}
  ul.warnings li.error {{ border-color:#a33; background:#f8e3e0; }}
  ul.warnings li.ok {{ border-color:#3d7a4a; background:#e8f2e8; }}
  .metric {{ display:inline-block; margin:0 16px 10px 0; min-width: 82px; }}
  .metric b {{ display:block; font-size:19px; }}
  .metric span {{ color:var(--muted); font-size:11px; text-transform:uppercase; letter-spacing:.06em; }}
  .compat {{ margin-top:16px; padding:10px 12px; background:#f2eadc; border:1px solid var(--line); border-radius:4px; font-size:12px; color:#55483a; }}
  footer {{ margin-top:22px; color:var(--muted); font-size:12px; border-top:1px solid var(--line); padding-top:12px; }}
  @media print {{ body {{ background:#fff; }} main {{ box-shadow:none; margin:0; max-width:none; }} }}
</style></head>
<body><main>
  <h1>宠物刺绣生产工单</h1>
  <div class="sub">项目 {html.escape(project_id)} · 修订 {html.escape(revision_id)} · {html.escape(engine_name)} · {html.escape(pes_ver)}</div>
  <div class="grid">
    <div><img alt="针迹预览" src="data:image/png;base64,{preview_b64}"></div>
    <div>
      <h2>核心指标与工时</h2>
      <div class="metric"><b>{metrics.stitch_count}</b><span>总针数</span></div>
      <div class="metric"><b>{metrics.color_changes}</b><span>换色次数</span></div>
      <div class="metric"><b>{metrics.jump_count}</b><span>有效跳针</span></div>
      <div class="metric"><b>{metrics.width_mm} × {metrics.height_mm}</b><span>尺寸 (mm)</span></div>
      <div class="metric"><b>{metrics.estimated_minutes_home} 分</b><span>家用机 600spm</span></div>
      <div class="metric"><b>{metrics.estimated_minutes_commercial} 分</b><span>商用机 850spm</span></div>
      <div class="metric"><b>{metrics.top_thread_m}m / {metrics.bobbin_thread_m}m</b><span>面线 / 底线</span></div>
      <h2>物理极值体检</h2>
      <p>微短针 (&lt;0.5mm): <b>{metrics.micro_stitch_count}</b> · 超长针 (&gt;7.0mm): <b>{metrics.long_stitch_count}</b> · 最大步长: <b>{metrics.max_stitch_mm} mm</b> · 局部密度峰值: <b>{metrics.max_density_per_4mm2} 针/4mm²</b></p>
      <h2>绣框与面料参数</h2>
      <p>{html.escape(config.hoop_size_mm)} mm · {html.escape(fabric_zh)} · 行距 {config.density_mm} mm · 拉缩补偿 {config.pull_comp_mm} mm · 底线 {html.escape(config.underlay)} · 轮廓 {html.escape(config.outline_mode)}</p>
      <h2>导出文件</h2>
      <ul>{files_html}</ul>
    </div>
  </div>
  <h2>实际施工换线顺序（Z轴由底至顶）</h2>
  <table><thead><tr><th>顺序</th><th>色号与名称</th><th>RGB</th><th>分块数</th><th>针数</th><th>面/底线</th><th>部位与针法</th></tr></thead>
  <tbody>{thread_rows}</tbody></table>
  {regions_section_html}
  <h2>Physical Linter 质检结论</h2>
  <ul class="warnings">{warning_html}</ul>
  <div class="compat">{html.escape(compat_note)}</div>
  <footer>由宠物照片转刺绣 MCP 工程化编译管线生成。正式大货前请在同款底布与衬纸上试绣验证。</footer>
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
    engine = engine_preference or ("zigzag" if adapter.available else "engineered-pyembroidery")
    stitch_paths: dict[str, Path] = {}
    sewing_palette: list[dict[str, Any]] = list(palette)
    compiled: _CompiledPattern | None = None
    editable_svg_path: Path | None = None
    regions_json_path: Path | None = None
    regions_catalog: list[dict[str, Any]] = []
    hybrid_embedded = False

    if engine == "zigzag" and adapter.available and not digit_config.region_overrides:
        for fmt in requested_formats:
            output_path = output_dir / f"design.{fmt}"
            if adapter.convert(clean_png, output_path, digit_config, fmt):
                stitch_paths[fmt] = output_path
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
        engine = "engineered-pyembroidery"
        log.info("stage3: using engineered pyembroidery PES v6 digitizer")
        compiled = _build_fallback_pattern(clean_png, digit_config, palette)
        sewing_palette = compiled.sewing_palette
        regions_catalog = compiled.regions_catalog
        stitch_paths = _write_formats(
            compiled.pattern,
            output_dir,
            requested_formats,
            region_blocks=compiled.region_blocks,
        )
        # Export Inkscape / Ink/Stitch native layered editable SVG.
        editable_svg_path = export_editable_svg(
            layers=compiled.svg_layers,
            width_mm=compiled.width_mm,
            height_mm=compiled.height_mm,
            output_path=output_dir / "design_editable.svg",
            title=f"Pet Embroidery {project_id} {revision_id}".strip(),
        )
        # Embed editable SVG into design.pes as a ZZSVG001 trailer when the Rust helper is available.
        if "pes" in stitch_paths and editable_svg_path.exists() and hybrid_pes.is_available():
            try:
                packed_pes = hybrid_pes.pack(
                    stitch_paths["pes"].read_bytes(),
                    editable_svg_path.read_text(encoding="utf-8"),
                    mode="trailer",
                )
                stitch_paths["pes"].write_bytes(packed_pes)
                hybrid_embedded = True
            except Exception as exc:  # noqa: BLE001
                log.warning("stage3: hybrid PES packing skipped (%s)", exc)
        # Export structured region catalog JSON for API/MCP/Studio region_overrides editing.
        pes_struct = inspect_pes_v6_structure(stitch_paths["pes"]) if "pes" in stitch_paths else {}
        if pes_struct:
            pes_struct["hybrid_svg_embedded"] = hybrid_embedded
        regions_payload = {
            "project_id": project_id,
            "revision_id": revision_id,
            "width_mm": round(compiled.width_mm, 2),
            "height_mm": round(compiled.height_mm, 2),
            "total_regions": len(regions_catalog),
            "enabled_regions": sum(1 for r in regions_catalog if r.get("enabled", True)),
            "override_count": sum(1 for r in regions_catalog if r.get("overridden", False)),
            "editable_svg": editable_svg_path.name,
            "pes_structure": pes_struct,
            "layers": [
                {
                    "layer_id": ly["layer_id"],
                    "label": ly["label"],
                    "z_order": ly["z_order"],
                    "thread_code": ly["thread_code"],
                    "thread_name": ly["thread_name"],
                    "thread_hex": ly["thread_hex"],
                    "region_ids": [r["region_id"] for r in ly["regions"]],
                }
                for ly in compiled.svg_layers
            ],
            "regions": regions_catalog,
        }
        regions_json_path = output_dir / "regions.json"
        regions_json_path.write_text(json.dumps(regions_payload, indent=2, ensure_ascii=False), encoding="utf-8")
    elif len(stitch_paths) < len(requested_formats):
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
    linter.metrics.region_count = len(regions_catalog)
    stats["region_count"] = len(regions_catalog)
    if editable_svg_path and editable_svg_path.exists():
        stats["editable_svg"] = editable_svg_path.name
    if regions_json_path and regions_json_path.exists():
        stats["regions_json"] = regions_json_path.name
    stats["hybrid_pes"] = hybrid_embedded
    if hybrid_embedded:
        stats["hybrid_mode"] = "trailer"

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
    preview_path = render_stitch_preview(primary_path, output_dir / "stage3_preview.png", sewing_palette)
    all_file_names = [path.name for path in stitch_paths.values()]
    if editable_svg_path and editable_svg_path.exists():
        all_file_names.append(editable_svg_path.name)
    if regions_json_path and regions_json_path.exists():
        all_file_names.append(regions_json_path.name)
    worksheet_path, worksheet_json_path = write_worksheet(
        output_html=output_dir / "worksheet.html",
        output_json=output_dir / "worksheet.json",
        project_id=project_id,
        revision_id=revision_id,
        config=digit_config,
        palette=sewing_palette,
        linter=linter,
        stats=stats,
        preview_path=preview_path,
        file_names=all_file_names,
        regions=regions_catalog,
    )
    log.info(
        "stage3: engine=%s formats=%s stitches=%s jumps=%s regions=%s pes_sections=%s %.1fx%.1fmm warnings=%s",
        engine,
        list(stitch_paths),
        linter.metrics.stitch_count,
        linter.metrics.jump_count,
        len(regions_catalog),
        linter.metrics.pes_sections,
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
        thread_palette=sewing_palette,
        editable_svg_path=editable_svg_path,
        regions_json_path=regions_json_path,
        regions=regions_catalog,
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
