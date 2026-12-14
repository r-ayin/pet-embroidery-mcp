"""Synthesise a valid v9 PES: header + N + blocks + object table + PEC."""
import argparse
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pointstream as ps
import synthesize as syn

MARK = bytes([0xFF, 0xFF, 0x00, 0x00])
HEADER_LEN = 0x142


def build_record(name, tmpl_body, points):
    header = bytearray(tmpl_body[:HEADER_LEN].ljust(HEADER_LEN, b"\0"))
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    x1, y1, x2, y2 = int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))
    struct.pack_into("<8h", header, 0, x1, y1, x2, y2, x1, y1, x2, y2)
    struct.pack_into("<6f", header, 0x10, 1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    payload = ps.encode([(int(round(x)), int(round(y)), 0, 0, 0, 0, 0) for x, y in points])
    return MARK + struct.pack("<H", len(name)) + name + bytes(header) + payload


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--template", required=True)
    ap.add_argument("--design", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--record", default="CEmbSpecialShape")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--cols", type=int, default=1, help="table rows per object")
    ap.add_argument("--keep-pec", action="store_true")
    args = ap.parse_args()

    tpl = Path(args.template).read_bytes()
    pec_t = struct.unpack("<I", tpl[8:12])[0]
    named = syn.named_blocks(tpl, pec_t)
    first = named[0][1]
    n_tpl = struct.unpack_from("<H", tpl, first - 2)[0]
    header = tpl[:first - 2]
    tbl_start = pec_t - 12 * n_tpl
    tmpl_table = tpl[tbl_start:pec_t]
    attr = next((b for b in named if b[0] == args.record), named[0])
    print(f"template N={n_tpl} head={len(header)} attr={attr[0]} table={len(tmpl_table)}")

    blocks = syn.stitch_blocks(Path(args.design))
    if args.limit:
        blocks = blocks[:args.limit]
    n_obj = len(blocks)

    out = bytearray(header)
    out += struct.pack("<H", n_obj)
    for pts in blocks:
        out += build_record(attr[0].encode(), attr[4], pts)
    for oid in range(n_obj):
        for _ in range(args.cols):
            out += struct.pack("<III", oid, 0, 1)
    if args.keep_pec:
        out += tpl[pec_t:]
        pec_len = len(tpl) - pec_t
    else:
        src = Path(args.design).read_bytes()
        out += src[ps.pec_offset(src):]
        pec_len = len(src) - ps.pec_offset(src)
    struct.pack_into("<I", out, 8, len(out) - pec_len)
    Path(args.out).write_bytes(bytes(out))
    print(f"wrote {args.out}: N={n_obj} rows={n_obj*args.cols} total={len(out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
