"""Shift points, rebuild bbox1 = exact extents, bbox2 = bbox1 + original deltas."""
import struct
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pointstream as ps
import synthesize as syn
src, dst, name, dx, dy = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], int(sys.argv[4]), int(sys.argv[5])
d = bytearray(src.read_bytes())
pec = struct.unpack("<I", d[8:12])[0]
target = next(b for b in syn.named_blocks(d, pec) if b[0] == name)
_n, start, body_start, body_end, body = target
head = body[:0x142]
bb = struct.unpack_from("<8h", head, 0)
b1 = bb[0:4]; b2 = bb[4:8]
delta = (b2[0]-b1[0], b2[1]-b1[1], b2[2]-b1[2], b2[3]-b1[3])
rec = ps.parse_record(body, name)
newg = [(g["x"]+dx, g["y"]+dy, g["h1x"]+dx, g["h1y"]+dy, g["h2x"]+dx, g["h2y"]+dy, g["flag"]) for g in rec["groups"]]
xs = [g[0] for g in newg]; ys = [g[1] for g in newg]
n1 = (min(xs), min(ys), max(xs), max(ys))
n2 = (n1[0]+delta[0], n1[1]+delta[1], n1[2]+delta[2], n1[3]+delta[3])
hdr = bytearray(head)
struct.pack_into("<8h", hdr, 0, n1[0], n1[1], n1[2], n1[3], n2[0], n2[1], n2[2], n2[3])
new_body = bytes(hdr) + ps.encode(newg, suffix=rec["suffix"])
new = d[:start] + d[start:body_start] + new_body + d[body_end:]
struct.pack_into("<I", new, 8, struct.unpack("<I", d[8:12])[0] + (len(new_body) - len(body)))
dst.write_bytes(bytes(new))
print("bbox1", n1, "delta", delta, "size", len(new), "was", len(d))