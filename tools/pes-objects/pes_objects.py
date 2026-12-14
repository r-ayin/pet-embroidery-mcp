"""List the parametric object records PE-DESIGN keeps inside a PES v9 file.

    python pes_objects.py DESIGN.pes [--json]

A #PES0090 file carries, next to the compiled stitches, one record per editable
object. Each record is a 2-byte MFC class tag plus a body:

    tag 0xFFFF -> new class: u16 schema, u16 name_len, name
    tag 0x8000|idx -> reference to a class already defined in this file

Body layout for the line family (CEmbLine, CEmbSpecialShape):

    +0x000  8 x i16   tight box (l, t, r, b) then grown box
    +0x010  6 x f32   affine; m4/m5 are the absolute translation in 0.1 mm
    +0x02E  u16       thread index (0-based, into the file thread table)
    +0x064  u16       fill density x10 (45 = 4.5 lines/mm)
    +0x076  u16       fill angle in degrees
    +0x12E  u16       derived counter (n - delta)
    +0x13A  u16       derived counter (n - delta)
    +0x142  u16 n + n x 7 x i16 points (x, y, h1x, h1y, h2x, h2y, flag)

The splitter in re8/split_elements_v2.py solves the element boundaries by
constraint, so this tool works on any v9 file - including the tutorial-cloned
headers our own writers emit.
"""

from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "re8"))
sys.path.insert(0, str(ROOT))

from split_elements_v2 import parse  # noqa: E402
import v9layout  # noqa: E402

POINT_AT = 0x142
LINE_CLASSES = {"CEmbLine", "CEmbSpecialShape"}


def describe(path: Path) -> dict:
    data = parse(path)
    d = data["data"]
    pec = data["pec"]
    table = v9layout.locate_thread_table(d, data["section_start"])
    colours = v9layout.thread_colours(d, data["section_start"])
    elements = []
    for index, (tag_off, body_off, length, kind, name) in enumerate(data["elems"]):
        body = d[body_off:body_off + length]
        item = dict(index=index, offset=tag_off, body=body_off, length=length,
                    kind=kind, name=name)
        if len(body) >= 0x80:
            box = struct.unpack_from("<8h", body, 0)
            item.update(box=box, thread=struct.unpack_from("<H", body, 0x2E)[0],
                        fill_thread=struct.unpack_from("<H", body, 0x96)[0],
                        density=struct.unpack_from("<H", body, 0x76)[0],
                        angle=struct.unpack_from("<H", body, 0x94)[0])
            item["bbox_mm"] = [round(v / 10.0, 2) for v in box[:4]]
        if name in LINE_CLASSES and len(body) >= POINT_AT + 2:
            n = struct.unpack_from("<H", body, POINT_AT)[0]
            item["points"] = n
            item["stream_ok"] = length == POINT_AT + 2 + 14 * n
        if item.get("thread") is not None and colours:
            idx = item["thread"]
            item["thread_hex"] = colours[idx]["hex"] if idx < len(colours) else None
        elements.append(item)
    return dict(path=str(path), file_bytes=len(d), pec=pec, count=data["count"],
                elements=len(elements), residual=data["residual"],
                table_start=data["table_start"],
                threads=[c["hex"] for c in colours], classes=data["classes"],
                objects=elements)


def main(argv: list[str]) -> int:
    as_json = "--json" in argv
    args = [a for a in argv if not a.startswith("--")]
    if not args:
        print(__doc__)
        return 2
    failed = 0
    for raw in args:
        path = Path(raw)
        try:
            info = describe(path)
        except Exception as exc:  # noqa: BLE001 - report and continue
            print("%s: %s: %s" % (path.name, type(exc).__name__, exc))
            failed += 1
            continue
        if as_json:
            print(json.dumps(info, ensure_ascii=False, indent=2))
            continue
        print("== %s: %d object(s), %d B, threads %s" % (
            path.name, info["elements"], info["file_bytes"], ",".join(info["threads"]) or "-"))
        for item in info["objects"]:
            extra = ""
            if "points" in item:
                extra += " n=%d" % item["points"]
            if "density" in item:
                extra += " density=%.1f" % (item["density"] / 10.0)
            if "angle" in item:
                extra += " angle=%d" % item["angle"]
            if item.get("thread_hex"):
                extra += " %s" % item["thread_hex"]
            print("   %3d %-16s @0x%06X body=%-6d%s" % (
                item["index"], item["name"], item["offset"], item["length"], extra))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))