"""Read the parametric object records that PE-DESIGN writes inside a PES file.

    python pes_objects.py DESIGN.pes [--json]

A `.pes` from PE-DESIGN carries, besides the compiled stitches, one record per
*object* (circle, line, rectangle, special shape, punch, built-in text). This tool
lists those records so a writer can reproduce them.

Layout measured on Brother's own samples (see docs/pes-object-protocol.md):

    FF FF 00 00            block marker
    u16  name_len
    char name[name_len]    "CEmbCirc", "CEmbLine", "CEmbRect", "CEmbSpecialShape",
                           "CEmbPunch", "CEmbAText", "CEmbNText", "CEmbDText", ...
    u16  bounds[4]         left, top, right, bottom          (0.01 mm)
    u16  margin[4]         the same box grown by the stitch margin
    f32  transform[4]      scale_x, shear, shear, scale_y
    ...                    the sewing settings of the object

This does not decode the settings yet; it prints them raw so the values can be
diffed between files.
"""

from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

MARK = b"\xff\xff\x00\x00"
OBJECT_TAGS = (
    b"CEmbCirc", b"CEmbLine", b"CEmbRect", b"CEmbRectF", b"CEmbSpecialShape",
    b"CEmbPunch", b"CEmbAText", b"CEmbNText", b"CEmbDText", b"CEmbSText", b"CEmbMText",
)


def read_objects(path: Path) -> list[dict]:
    data = path.read_bytes()
    if not data.startswith(b"#PES"):
        raise SystemExit(f"{path}: not a PES file")
    pec = struct.unpack("<I", data[8:12])[0]
    out = []
    i = 12
    while True:
        j = data.find(MARK, i, pec)
        if j < 0:
            break
        name_len = struct.unpack_from("<H", data, j + 4)[0]
        name = data[j + 6:j + 6 + name_len]
        start = j + 6 + name_len
        nxt = data.find(MARK, start, pec)
        end = nxt if nxt > 0 else pec
        if name in OBJECT_TAGS and end - start >= 32:
            body = data[start:end]
            bounds = struct.unpack("<4H", body[0:8])
            margin = struct.unpack("<4H", body[8:16])
            scale = struct.unpack("<4f", body[16:32])
            out.append({
                "offset": start,
                "type": name.decode(),
                "length": len(body),
                "bounds_001mm": [b / 100 for b in bounds],
                "margin_001mm": [b / 100 for b in margin],
                "transform": [round(v, 5) for v in scale],
                "settings_head": body[32:32 + 32].hex(),
            })
            i = start
        else:
            i = j + 1
    return out


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__)
        return 2
    for arg in args:
        p = Path(arg)
        objs = read_objects(p)
        if "--json" in sys.argv:
            print(json.dumps({"file": p.name, "objects": objs}, indent=2))
            continue
        print(f"== {p.name}: {len(objs)} object(s)")
        for o in objs:
            print(f"   {o['type']:<18} @{o['offset']:#07x} len={o['length']:<6} "
                  f"bbox={o['bounds_001mm']} scale={o['transform'][0]},{o['transform'][3]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
