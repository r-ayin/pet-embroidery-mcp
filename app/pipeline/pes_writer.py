"""Structured PES v6 (#PES0060) writer with per-region CSewSeg sections and structural verifier.

Standard pyembroidery PES output collapses every stitch between two JUMPs into a
single anonymous block, which fuses distinct regions whenever hidden underpaths
connect them. This module preserves full PE-Design / Hatch / Embrilliance / hardware
compatibility while writing:

1. PES v6 header (#PES0060) with full extended RGB thread table (exact sRGB,
   catalog number, thread name, brand and chart).
2. Explicit CSewSeg stitch sections aligned to each logical (color, region_id)
   block — separated by 0x8003 section markers with an accurate colorlog and
   PES v6 section order table — so desktop editors can isolate individual regions
   without breaking machine-level underpath continuity in the PEC execution block.
3. Full PEC execution block (machine stitches, trims, jumps, color changes,
   48x38 1-bit machine thumbnail) and PES v6 colour addendum.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

import pyembroidery as pe
from pyembroidery import PesWriter as pw


@dataclass
class RegionStitchBlock:
    """Stitch command slice belonging to one logical editable region."""

    region_id: str
    color_index: int  # 0-based index into pattern.threadlist
    role: str
    z_layer: int
    # List of continuous stitch runs in 0.1 mm integer PEC units: [[(x, y), ...], ...]
    stitch_runs: list[list[tuple[int, int]]] = field(default_factory=list)
    # Optional travel segment connecting previous cursor to this region's start.
    travel_from: tuple[int, int] | None = None
    stitch_start_index: int = 0
    stitch_end_index: int = 0


def _write_structured_sewseg(
    f: Any,
    pattern: pe.EmbPattern,
    region_blocks: Sequence[RegionStitchBlock],
    chart: Sequence[pe.EmbThread],
    left: float,
    bottom: float,
    cx: float,
    cy: float,
) -> tuple[int, list[list[int]]]:
    """Write CSewSeg sections preserving per-region boundaries."""

    section = 0
    colorlog: list[list[int]] = []
    previous_color_code = -1
    first_section = True
    adjust_x = left + cx
    adjust_y = bottom + cy

    # Map pattern thread index -> chart color index (usually identity when chart == threadlist).
    thread_to_chart: list[int] = []
    for t in pattern.threadlist:
        try:
            idx = t.find_nearest_color_index(chart)
        except Exception:  # noqa: BLE001
            idx = 0
        thread_to_chart.append(idx)

    stitched_x = 0
    stitched_y = 0

    def _emit_section(flag: int, color_code: int, points: Sequence[tuple[float, float]]) -> None:
        nonlocal section, previous_color_code, first_section
        if not points:
            return
        if not first_section:
            pw.write_int_16le(f, 0x8003)  # section continuation delimiter
        first_section = False
        if previous_color_code != color_code:
            colorlog.append([section, color_code])
            previous_color_code = color_code
        pw.write_int_16le(f, flag)
        pw.write_int_16le(f, color_code)
        pw.write_int_16le(f, len(points))
        for px, py in points:
            pw.write_int_16le(f, int(round(px)))
            pw.write_int_16le(f, int(round(py)))
        section += 1

    for blk in region_blocks:
        if not blk.stitch_runs:
            continue
        color_code = (
            thread_to_chart[blk.color_index]
            if 0 <= blk.color_index < len(thread_to_chart)
            else 0
        )

        # Emit a jump/travel marker if entering this region from a distant previous cursor.
        first_pt = blk.stitch_runs[0][0]
        if blk.travel_from is not None:
            tx, ty = blk.travel_from
            if tx != first_pt[0] or ty != first_pt[1]:
                _emit_section(
                    1,
                    color_code,
                    [
                        (tx - adjust_x, ty - adjust_y),
                        (first_pt[0] - adjust_x, first_pt[1] - adjust_y),
                    ],
                )

        # Emit each continuous run inside this region as its own cleanly bounded stitch section.
        for run_i, run in enumerate(blk.stitch_runs):
            if len(run) < 2:
                continue
            if run_i > 0:
                prev_end = blk.stitch_runs[run_i - 1][-1]
                cur_start = run[0]
                if prev_end != cur_start:
                    _emit_section(
                        1,
                        color_code,
                        [
                            (prev_end[0] - adjust_x, prev_end[1] - adjust_y),
                            (cur_start[0] - adjust_x, cur_start[1] - adjust_y),
                        ],
                    )
            adj_pts = [(pt[0] - adjust_x, pt[1] - adjust_y) for pt in run]
            _emit_section(0, color_code, adj_pts)
            stitched_x, stitched_y = run[-1]

    # Fallback: if no structured blocks were emitted, delegate to pyembroidery default.
    if section == 0:
        return pw.write_pes_embsewseg_segments(f, pattern, chart, left, bottom, cx, cy)

    pw.write_int_16le(f, len(colorlog))
    for log_item in colorlog:
        pw.write_int_16le(f, log_item[0])
        pw.write_int_16le(f, log_item[1])

    return section, colorlog


def write_pes_v6_structured(
    pattern: pe.EmbPattern,
    output_path: str | Path,
    region_blocks: Sequence[RegionStitchBlock] | None = None,
) -> dict[str, Any]:
    """Write a PES v6 (#PES0060) file with per-region CSewSeg sections and exact RGB threads."""

    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    # If no structured region blocks are supplied, fall back cleanly to pyembroidery PES v6.
    if not region_blocks:
        pe.write_pes(pattern, str(path), {"version": 6})
        return inspect_pes_v6_structure(path)

    pattern.fix_color_count()
    pattern.interpolate_stop_as_duplicate_color()
    chart = pattern.threadlist

    bounds = pattern.bounds()
    if not bounds or bounds[0] is None:
        pe.write_pes(pattern, str(path), {"version": 6})
        return inspect_pes_v6_structure(path)

    cx = (bounds[2] + bounds[0]) / 2.0
    cy = (bounds[3] + bounds[1]) / 2.0
    left = bounds[0] - cx
    top = bounds[1] - cy
    right = bounds[2] - cx
    bottom = bounds[3] - cy

    with path.open("wb") as f:
        pw.write_string_utf8(f, pw.PES_VERSION_6_SIGNATURE)
        placeholder_pec_block = f.tell()
        pw.write_int_32le(f, 0)

        pw.write_pes_header_v6(pattern, f, chart, 1)
        pw.write_int_16le(f, 0xFFFF)
        pw.write_int_16le(f, 0x0000)

        pw.write_pes_string_16(f, pw.EMB_ONE)
        placeholder_sections = pw.write_pes_sewsegheader(f, left, top, right, bottom)
        pw.write_int_16le(f, 0xFFFF)
        pw.write_int_16le(f, 0x0000)

        pw.write_pes_string_16(f, pw.EMB_SEG)
        sections, colorlog = _write_structured_sewseg(
            f, pattern, region_blocks, chart, left, bottom, cx, cy
        )

        # Patch section count inside CEmbOne header.
        after_seg = f.tell()
        f.seek(placeholder_sections, 0)
        pw.write_int_16le(f, sections)
        f.seek(after_seg, 0)

        # End of CEmbOne blocks.
        pw.write_int_16le(f, 0x0000)
        pw.write_int_16le(f, 0x0000)

        # PES v6 section order tree.
        pw.write_int_32le(f, 0)
        pw.write_int_32le(f, 0)
        for i in range(len(colorlog)):
            pw.write_int_32le(f, i)
            pw.write_int_32le(f, 0)

        # Patch PEC block offset pointer and write PEC + PES v6 addendum.
        pec_offset = f.tell()
        f.seek(placeholder_pec_block, 0)
        pw.write_int_32le(f, pec_offset)
        f.seek(pec_offset, 0)

        color_info = pw.write_pec(pattern, f)
        pw.write_pes_addendum(f, color_info)
        pw.write_int_16le(f, 0x0000)

    return inspect_pes_v6_structure(path)


def inspect_pes_v6_structure(path: str | Path) -> dict[str, Any]:
    """Parse key structural headers from a PES file for verification and Linter reporting."""

    raw = Path(path).read_bytes()
    if len(raw) < 12:
        return {"valid": False, "version": "", "pec_offset": 0, "cembone_count": 0, "csewseg_sections": 0}

    version = raw[:8].decode("ascii", errors="ignore")
    pec_offset = struct.unpack_from("<I", raw, 8)[0]
    pes_section = raw[: min(len(raw), pec_offset)] if pec_offset <= len(raw) else raw

    cembone_count = pes_section.count(b"\x07\x00CEmbOne")
    csewseg_count = pes_section.count(b"\x07\x00CSewSeg")

    # Read patched section count right before the first CSewSeg header if present.
    sections = 0
    idx_seg = pes_section.find(b"\x07\x00CSewSeg")
    if idx_seg >= 6:
        # Layout before CSewSeg: [u16 sections][0xFFFF][0x0000][\x07\x00CSewSeg]
        sections = struct.unpack_from("<H", pes_section, idx_seg - 6)[0]

    return {
        "valid": version.startswith("#PES") and 12 < pec_offset < len(raw),
        "version": version,
        "pec_offset": pec_offset,
        "file_size": len(raw),
        "cembone_count": cembone_count,
        "csewseg_count": csewseg_count,
        "csewseg_sections": sections,
    }
