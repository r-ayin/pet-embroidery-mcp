"""PE-Design oriented audit of a .pes file.

    python scripts/audit_pes_pe_design.py design.pes [--max-blocks 180]

Byte-level gates (header, PEC header, colour table, thumbnails, hoop) are read
directly. Stitch-level gates use pyembroidery's decoder when it is importable,
because a hand-written PEC decoder is easy to get subtly wrong - an earlier
version of this script mis-decoded the 12-bit encoding and reported phantom
12 mm stitches and zero-length repeats. The Brother samples shipped with
PE-DESIGN sit at median 1.5-2.6 mm, p99 4.0-5.7 mm, max 4.3-8.1 mm, so the
thresholds below follow measured reality, not a guess.

Exit code 1 on a hard failure, 0 otherwise.
"""

from __future__ import annotations

import argparse
import json
import math
import struct
import sys
from pathlib import Path

try:
    import pyembroidery as pe
except ImportError:  # pragma: no cover - only used when the venv is missing
    pe = None

MAX_STITCH_MM = 12.1          # machine limit
BROTHER_MAX_MM = 8.1          # observed maximum in Brother's own samples
MAX_BLOCKS = 180              # leaves room below the PEC ceiling of 256


def _parse_hoop(spec: str | None) -> tuple[float, float] | None:
    if not spec:
        return None
    parts = spec.lower().split("x")
    if len(parts) != 2:
        raise ValueError(f"invalid hoop specification {spec!r}; expected WxH (e.g. 130x180)")
    return float(parts[0]), float(parts[1])


def byte_gates(
    data: bytes,
    max_blocks: int = MAX_BLOCKS,
    hoop_override: tuple[float, float] | None = None,
) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    m: dict = {"file_size": len(data)}

    if len(data) < 560:
        return {"errors": ["file too small to be a PES"], "warnings": [], "metrics": m}

    magic = data[:8].decode("ascii", errors="replace")
    pec_offset = struct.unpack("<I", data[8:12])[0]
    m.update({"header": magic, "pec_offset": pec_offset})
    if magic == "#PES0001":
        hoop_code, _, obj_count = struct.unpack("<HHH", data[12:18])
        m.update({"hoop_code": hoop_code, "object_count": obj_count})
    else:
        hoop_code = struct.unpack("<H", data[12:14])[0]
        obj_count = None
        m["hoop_code"] = hoop_code

    if magic not in ("#PES0001", "#PES0060", "#PES0090"):
        errors.append(f"unexpected PES version header {magic!r}")
    if not (18 < pec_offset < len(data) - 532):
        return {"errors": errors + [f"pec_offset {pec_offset} out of range"], "warnings": [], "metrics": m}

    pes = data[12:pec_offset]
    cem, csew = pes.count(b"CEmbOne"), pes.count(b"CSewSeg")
    m.update({"cembone": cem, "csewseg": csew})
    if magic == "#PES0090":
        # Native #PES0090 object containers (e.g. CEmbLine/CEmbCirc/CEmbRect) legitimately
        # omit CEmbOne/CSewSeg (verified on 24/42 official PE-DESIGN NEXT samples),
        # but CSewSeg must still be paired with CEmbOne when present.
        v9_obj_tags = sum(
            pes.count(tag)
            for tag in (
                b"CEmbLine",
                b"CEmbCirc",
                b"CEmbRect",
                b"CEmbSpecialShape",
                b"CEmbPunch",
                b"CEmbBezier",
                b"CSewFigSeg",
            )
        )
        m["v9_object_classes"] = v9_obj_tags
        if csew > 0 and cem == 0:
            errors.append(f"unpaired v9 stitch container: CEmbOne={cem} CSewSeg={csew}")
        elif cem == 0 and csew == 0 and v9_obj_tags == 0:
            errors.append("truncated #PES0090: no stitch blocks and no v9 object records")
    elif cem == 0 or csew == 0:
        errors.append(f"truncated PES: CEmbOne={cem} CSewSeg={csew}")
    elif magic == "#PES0001" and obj_count is not None and obj_count != cem:
        # The v1 header declares the object count at offset 16; v6/v9 use a different
        # layout there, so the comparison only makes sense for v1.
        errors.append(f"header object_count={obj_count} but {cem} CEmbOne block(s)")

    pec = data[pec_offset:]
    if not pec.startswith(b"LA:"):
        errors.append(f"PEC does not start with 'LA:': {pec[:8]!r}")
    if any(b < 0x20 or b > 0x7E for b in pec[3:19]):
        errors.append(f"PEC name is not ASCII: {pec[3:19]!r}")

    colour_count = pec[48] + 1
    colours = list(pec[49: 49 + colour_count])
    m.update({"colour_blocks": colour_count, "brother_indices": colours})
    if colour_count > 256:
        errors.append(f"{colour_count} colour blocks exceeds the PEC limit of 256")
    elif colour_count > max_blocks:
        warnings.append(f"{colour_count} blocks above the {max_blocks} budget")
    bad = [c for c in colours if not (1 <= c <= 64)]
    if bad:
        errors.append(f"colour indices outside the Brother 1..64 table: {bad}")

    graphic_offset = pec[514] | (pec[515] << 8) | (pec[516] << 16)
    width_mm = struct.unpack("<H", pec[520:522])[0] / 10.0
    height_mm = struct.unpack("<H", pec[522:524])[0] / 10.0
    m.update({"width_mm": width_mm, "height_mm": height_mm})

    if hoop_override is not None:
        hoop = hoop_override
    elif magic == "#PES0001" and hoop_code == 0:
        hoop = (100.0, 100.0)
    else:
        hoop = (130.0, 180.0)
    if width_mm > hoop[0] + 0.5 or height_mm > hoop[1] + 0.5:
        errors.append(f"design {width_mm}x{height_mm} mm exceeds hoop {hoop[0]}x{hoop[1]} mm")

    thumb_bytes = len(pec) - (512 + graphic_offset)
    need = (1 + colour_count) * 228
    if thumb_bytes < need:
        errors.append(f"thumbnails truncated: need {need} B, have {thumb_bytes} B")

    m["repeated_colour_blocks"] = len(colours) - len(set(colours))
    m["same_colour_adjacent"] = sum(1 for k in range(1, len(colours)) if colours[k] == colours[k - 1])
    return {"errors": errors, "warnings": warnings, "metrics": m}


def stitch_gates(path: Path) -> dict:
    if pe is None:
        return {"errors": [], "warnings": ["pyembroidery missing: stitch-level gates skipped"], "metrics": {}}

    errors: list[str] = []
    warnings: list[str] = []
    pattern = pe.read(str(path))
    blocks: list[dict] = []
    cur = {"stitches": 0, "max": 0.0, "over_limit": 0, "jumps": 0, "trims": 0}
    last = None
    for x, y, cmd in pattern.stitches:
        if cmd == pe.STITCH:
            if last is not None:
                d = math.hypot(x - last[0], y - last[1]) / 10.0
                cur["stitches"] += 1
                cur["max"] = max(cur["max"], d)
                if d > MAX_STITCH_MM:
                    cur["over_limit"] += 1
            last = (x, y)
        elif cmd == pe.JUMP:
            cur["jumps"] += 1
            last = None
        elif cmd == pe.TRIM:
            cur["trims"] += 1
            last = None
        elif cmd == pe.COLOR_CHANGE:
            blocks.append(cur)
            cur = {"stitches": 0, "max": 0.0, "over_limit": 0, "jumps": 0, "trims": 0}
            last = None
    blocks.append(cur)

    for i, b in enumerate(blocks):
        if b["over_limit"]:
            errors.append(f"block #{i}: {b['over_limit']} stitches over {MAX_STITCH_MM} mm (max {b['max']:.2f})")
        elif b["max"] > BROTHER_MAX_MM:
            warnings.append(f"block #{i}: longest stitch {b['max']:.2f} mm exceeds Brother sample maximum {BROTHER_MAX_MM} mm")
        if b["stitches"] == 0:
            warnings.append(f"block #{i}: no stitches")

    total = sum(b["stitches"] for b in blocks)
    metrics = {
        "stitches": total,
        "stitch_blocks": len(blocks),
        "longest_stitch_mm": round(max((b["max"] for b in blocks), default=0.0), 2),
        "jumps": sum(b["jumps"] for b in blocks),
        "trims": sum(b["trims"] for b in blocks),
    }
    return {"errors": errors, "warnings": warnings, "metrics": metrics}


def audit(
    path: Path,
    max_blocks: int = MAX_BLOCKS,
    hoop_override: tuple[float, float] | None = None,
) -> dict:
    data = path.read_bytes()
    b = byte_gates(data, max_blocks=max_blocks, hoop_override=hoop_override)
    s = stitch_gates(path)
    errors = b["errors"] + s["errors"]
    warnings = b["warnings"] + s["warnings"]
    metrics = {"file": path.name, **b["metrics"], **s["metrics"]}
    if metrics.get("colour_blocks") and metrics.get("stitch_blocks"):
        if metrics["colour_blocks"] != metrics["stitch_blocks"]:
            warnings.append(
                f"{metrics['colour_blocks']} colour entries vs {metrics['stitch_blocks']} sewn blocks"
            )
    return {"passed": not errors, "errors": errors, "warnings": warnings, "metrics": metrics}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PE-Design oriented audit of a .pes file")
    ap.add_argument("path", type=Path, help="Path to the .pes file")
    ap.add_argument("--max-blocks", type=int, default=MAX_BLOCKS, help="Warn if colour blocks exceed this budget")
    ap.add_argument("--hoop", default=None, help="Optional hoop size override WxH in mm (e.g. 130x180)")
    args = ap.parse_args(argv)
    report = audit(args.path, max_blocks=args.max_blocks, hoop_override=_parse_hoop(args.hoop))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
