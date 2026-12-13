"""Inkscape / Ink/Stitch compatible layered vector SVG exporter (design_editable.svg).

Produces a production-editable vector source aligned 1:1 with the compiled PES file:
- Physical millimetre canvas (`width="Wmm" height="Hmm" viewBox="0 0 W H"`).
- Two-level semantic object hierarchy:
    Level 1: `<g inkscape:groupmode="layer" id="layer_..." inkscape:label="...">`
             ordered by Z-axis sewing sequence (bottom fill -> secondary -> top outline/highlights).
    Level 2: One `<path>` per independent geometric region (with true interior holes
             via `fill-rule="evenodd"` and Chaikin-smoothed vector curves), annotated
             with both native `inkstitch:*` embroidery parameters and `data-*` metadata.
- Opening this SVG in Inkscape + Ink/Stitch, Adobe Illustrator, CorelDRAW or Wilcom
  lets an operator select, reshape, recolour, delete or retune any single region
  (e.g. left ear, right ear, feather, eye catchlight, outer satin border) losslessly.
"""

from __future__ import annotations

import html
import math
from pathlib import Path
from typing import Any, Sequence

import cv2
import numpy as np

PointMM = tuple[float, float]


def _chaikin_smooth_closed(points: Sequence[PointMM], iterations: int = 1) -> list[PointMM]:
    """Corner-cutting Chaikin subdivision for crisp, editable vector curves."""

    pts = list(points)
    if len(pts) > 2 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-4:
        pts = pts[:-1]
    if len(pts) < 4:
        return pts
    for _ in range(iterations):
        nxt: list[PointMM] = []
        n = len(pts)
        for i in range(n):
            p0 = pts[i]
            p1 = pts[(i + 1) % n]
            q = (0.75 * p0[0] + 0.25 * p1[0], 0.75 * p0[1] + 0.25 * p1[1])
            r = (0.25 * p0[0] + 0.75 * p1[0], 0.25 * p0[1] + 0.75 * p1[1])
            nxt.extend([q, r])
        pts = nxt
    return pts


def extract_region_svg_paths(
    mask: np.ndarray,
    *,
    x0: int,
    y0: int,
    mm_per_px: float,
    simplify_mm: float = 0.28,
) -> list[list[PointMM]]:
    """Extract outer contour + interior hole loops (RETR_CCOMP) as smooth mm polygons."""

    contours, hierarchy = cv2.findContours(mask.astype(np.uint8), cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    if not contours or hierarchy is None:
        return []
    loops: list[list[PointMM]] = []
    eps_px = max(0.6, simplify_mm / max(mm_per_px, 1e-6))
    for cnt in contours:
        if len(cnt) < 3:
            continue
        arc_mm = cv2.arcLength(cnt, True) * mm_per_px
        if arc_mm < 1.2:
            continue
        approx = cv2.approxPolyDP(cnt, eps_px, True).reshape(-1, 2)
        if len(approx) < 3:
            approx = cnt.reshape(-1, 2)
        pts = [((float(px) - x0) * mm_per_px, (float(py) - y0) * mm_per_px) for px, py in approx]
        smoothed = _chaikin_smooth_closed(pts, iterations=1) if len(pts) >= 5 else pts
        if len(smoothed) >= 3:
            loops.append(smoothed)
    return loops


def _loops_to_svg_d(loops: Sequence[Sequence[PointMM]], closed: bool = True) -> str:
    parts: list[str] = []
    for loop in loops:
        if len(loop) < 2:
            continue
        cmds = [f"M {loop[0][0]:.2f},{loop[0][1]:.2f}"]
        for px, py in loop[1:]:
            cmds.append(f"L {px:.2f},{py:.2f}")
        if closed:
            cmds.append("Z")
        parts.append(" ".join(cmds))
    return " ".join(parts)


def export_editable_svg(
    *,
    layers: Sequence[dict[str, Any]],
    width_mm: float,
    height_mm: float,
    output_path: Path,
    title: str = "Pet Embroidery Editable Layers",
) -> Path:
    """Write a layered Inkscape/Ink/Stitch editable SVG to output_path.

    Each entry in `layers` has:
      - layer_id: str
      - label: str
      - thread_code: str
      - thread_name: str
      - thread_hex: str
      - thread_brand: str
      - z_order: int
      - regions: list[dict] with keys:
          region_id, label, role, z_layer, loops_mm, is_stroke_only,
          stroke_width_mm, angle_deg, density_mm, pull_comp_mm, underlay,
          stitch_style, area_mm2, stitch_count, stitch_start, stitch_end, enabled
    """

    w = max(1.0, round(float(width_mm), 2))
    h = max(1.0, round(float(height_mm), 2))
    lines: list[str] = [
        '<?xml version="1.0" encoding="UTF-8" standalone="no"?>',
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" '
            f'xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" '
            f'xmlns:inkstitch="http://inkstitch.org/namespace" '
            f'xmlns:sodipodi="http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd" '
            f'width="{w:.2f}mm" height="{h:.2f}mm" viewBox="0 0 {w:.2f} {h:.2f}" version="1.1">'
        ),
        f"  <title>{html.escape(title)}</title>",
        '  <sodipodi:namedview inkscape:document-units="mm" units="mm" />',
    ]

    for layer in layers:
        layer_id = html.escape(str(layer["layer_id"]))
        layer_label = html.escape(str(layer["label"]))
        t_hex = html.escape(str(layer.get("thread_hex") or "#333333"))
        t_code = html.escape(str(layer.get("thread_code") or ""))
        t_name = html.escape(str(layer.get("thread_name") or ""))
        t_brand = html.escape(str(layer.get("thread_brand") or ""))
        z_order = int(layer.get("z_order", 0))

        lines.append(
            f'  <g inkscape:groupmode="layer" id="{layer_id}" inkscape:label="{layer_label}" '
            f'data-z-order="{z_order}" data-thread-brand="{t_brand}" '
            f'data-thread-code="{t_code}" data-thread-name="{t_name}" data-thread-hex="{t_hex}">'
        )

        for reg in layer.get("regions", []):
            loops = reg.get("loops_mm") or []
            if not loops:
                continue
            d_attr = _loops_to_svg_d(loops, closed=True)
            if not d_attr:
                continue
            rid = html.escape(str(reg["region_id"]))
            rlabel = html.escape(str(reg.get("label") or rid))
            role = str(reg.get("role") or "base_fill")
            is_stroke_only = bool(reg.get("is_stroke_only", False))
            stroke_w = float(reg.get("stroke_width_mm") or 2.2)
            angle_deg = float(reg.get("angle_deg", 0.0))
            density_mm = float(reg.get("density_mm", 0.42))
            pull_comp_mm = float(reg.get("pull_comp_mm", 0.30))
            underlay = str(reg.get("underlay") or "auto")
            enabled = bool(reg.get("enabled", True))
            area_mm2 = float(reg.get("area_mm2", 0.0))
            st_count = int(reg.get("stitch_count", 0))
            st_start = int(reg.get("stitch_start", 0))
            st_end = int(reg.get("stitch_end", 0))

            # Build visual style + presentation attributes + Ink/Stitch native embroidery parameters.
            ink_attrs: list[str] = []
            if is_stroke_only or role in ("satin_border", "triple_run", "single_run", "fine_line"):
                pres_attrs = f'fill="none" stroke="{t_hex}" stroke-width="{stroke_w:.2f}"'
                style = (
                    f"fill:none;stroke:{t_hex};stroke-width:{stroke_w:.2f};"
                    f"stroke-linecap:round;stroke-linejoin:round"
                )
                if not enabled:
                    style += ";display:none"
                if role == "satin_border":
                    ink_attrs.append('inkstitch:satin_column="True"')
                    ink_attrs.append(f'inkstitch:zigzag_spacing_mm="{density_mm:.2f}"')
                    ink_attrs.append(f'inkstitch:pull_compensation_mm="{pull_comp_mm:.2f}"')
                    if underlay != "none":
                        ink_attrs.append('inkstitch:contour_underlay="True"')
                elif role in ("triple_run", "fine_line"):
                    ink_attrs.append('inkstitch:running_stitch_length_mm="2.00"')
                    ink_attrs.append('inkstitch:bean_stitch_repeats="1"')
                else:
                    ink_attrs.append('inkstitch:running_stitch_length_mm="2.00"')
            else:
                pres_attrs = f'fill="{t_hex}" fill-rule="evenodd" stroke="none"'
                style = f"fill:{t_hex};fill-rule:evenodd;stroke:none"
                if not enabled:
                    style += ";display:none"
                ink_attrs.append('inkstitch:fill_method="auto_fill"')
                ink_attrs.append(f'inkstitch:angle="{angle_deg:.1f}"')
                ink_attrs.append(f'inkstitch:row_spacing_mm="{density_mm:.2f}"')
                ink_attrs.append('inkstitch:max_stitch_length_mm="4.00"')
                ink_attrs.append('inkstitch:stagger="4"')
                ink_attrs.append(f'inkstitch:expand_mm="{pull_comp_mm:.2f}"')
                ink_attrs.append(f'inkstitch:fill_underlay="{"True" if underlay != "none" else "False"}"')

            ink_str = " ".join(ink_attrs)
            lines.append(
                f'    <path id="{rid}" inkscape:label="{rlabel}" '
                f'{pres_attrs} style="{style}" d="{d_attr}" {ink_str} '
                f'data-region-id="{rid}" data-role="{html.escape(role)}" '
                f'data-z-layer="{int(reg.get("z_layer", 1))}" '
                f'data-area-mm2="{area_mm2:.2f}" data-stitch-count="{st_count}" '
                f'data-stitch-start="{st_start}" data-stitch-end="{st_end}" '
                f'data-enabled="{"true" if enabled else "false"}" />'
            )

        lines.append("  </g>")

    lines.append("</svg>\n")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines), encoding="utf-8")
    return output_path
