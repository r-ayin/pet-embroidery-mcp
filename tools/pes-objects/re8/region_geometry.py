"""Read Stage 3 regions: polygons from design_editable.svg, parameters from regions.json.

Stage 3 writes two files that describe the same set of colour regions:

  regions.json        one row per region: role, angle_deg, density_mm, thread_hex,
                      area, stitch span - everything except the outline
  design_editable.svg one <path> per region, carrying data-region-id plus a
                      plain polyline outline in millimetres

This module joins them back into polygons ready for the v9 region writer.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
import xml.etree.ElementTree as ET

FILL_ROLES = {"base_fill", "secondary_fill", "micro_highlight", "wide_satin"}
STROKE_ROLES = {"satin_border", "triple_run", "fine_line", "narrow_satin", "outline"}

_NUM = re.compile(r"-?\d+(?:\.\d+)?")


@dataclass
class Region:
    region_id: str
    role: str
    thread_hex: str
    density_mm: float
    angle_deg: float
    z_layer: int
    points: list[tuple[float, float]] = field(default_factory=list)
    closed: bool = True

    @property
    def is_fill(self) -> bool:
        return self.role in FILL_ROLES

    @property
    def is_stroke(self) -> bool:
        return self.role in STROKE_ROLES


def parse_polyline(d: str) -> tuple[list[tuple[float, float]], bool]:
    """Read the M/L/Z subset Stage 3 emits; returns points and whether it closes."""
    tokens = re.findall(r"[MLZmlz]|-?\d+(?:\.\d+)?", d or "")
    points: list[tuple[float, float]] = []
    closed = False
    pending: list[float] = []
    for tok in tokens:
        if tok in "MLml":
            if len(pending) >= 2:
                points.append((pending[-2], pending[-1]))
            pending = []
            if tok in "ml" and points:
                closed = closed or False
        elif tok in "Zz":
            closed = True
        else:
            pending.append(float(tok))
            if len(pending) == 2:
                points.append((pending[0], pending[1]))
                pending = []
    if len(pending) >= 2:
        points.append((pending[-2], pending[-1]))
    return points, closed


def _attr(el, suffix: str) -> str | None:
    for key, value in el.attrib.items():
        if key.endswith(suffix):
            return value
    return None


def load_regions(svg_path: Path | str, regions_path: Path | str | None = None) -> list[Region]:
    svg_path = Path(svg_path)
    regions_path = Path(regions_path) if regions_path else svg_path.with_name("regions.json")
    meta = json.loads(regions_path.read_text(encoding="utf-8"))
    rows = meta["regions"] if isinstance(meta, dict) else meta
    by_id = {row["region_id"]: row for row in rows}

    shapes: dict[str, tuple[list[tuple[float, float]], bool]] = {}
    tree = ET.parse(svg_path)
    for el in tree.iter():
        if not el.tag.endswith("path"):
            continue
        rid = _attr(el, "region-id") or _attr(el, "label")
        if not rid:
            continue
        points, closed = parse_polyline(el.get("d", ""))
        if len(points) >= 3:
            shapes[rid] = (points, closed or el.get("d", "").strip().upper().endswith("Z"))

    regions: list[Region] = []
    for rid, (points, closed) in shapes.items():
        row = by_id.get(rid)
        if not row:
            continue
        regions.append(
            Region(
                region_id=rid,
                role=str(row.get("role", "")),
                thread_hex=str(row.get("thread_hex", "#000000")),
                density_mm=float(row.get("density_mm") or 0.4),
                angle_deg=float(row.get("angle_deg") or 0.0),
                z_layer=int(row.get("z_layer") or 0),
                points=points,
                closed=closed,
            )
        )
    regions.sort(key=lambda r: (r.z_layer, r.region_id))
    return regions


def simplify(points, tolerance: float = 0.05) -> list[tuple[float, float]]:
    """Drop points closer than tolerance to keep element streams small."""
    if not points:
        return []
    kept = [points[0]]
    for x, y in points[1:]:
        px, py = kept[-1]
        if abs(x - px) + abs(y - py) >= tolerance:
            kept.append((x, y))
    if kept[-1] != points[-1]:
        kept.append(points[-1])
    return kept
