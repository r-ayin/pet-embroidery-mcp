"""Duplicate a CEmbCirc object record inside a v9 sample, at new bounds.

Proves that adding a record is safe (PEC offset patched) and that the reader
picks it up - the first step towards generating records for our own designs.
"""
import struct
import sys
from pathlib import Path

MARK = bytes([0xFF, 0xFF, 0x00, 0x00])

src, dst = Path(sys.argv[1]), Path(sys.argv[2])
dx_mm, dy_mm = float(sys.argv[3]), float(sys.argv[4])

d = bytearray(src.read_bytes())
pec = struct.unpack("<I", d[8:12])[0]

def find_circ(buf, end):
    i = 12
    while True:
        j = buf.find(MARK, i, end)
        if j < 0:
            return None
        ln = struct.unpack_from("<H", buf, j + 4)[0]
        if bytes(buf[j + 6:j + 6 + ln]) == b"CEmbCirc":
            return j, ln
        i = j + 1

j, ln = find_circ(d, pec)
if j is None:
    raise SystemExit("no CEmbCirc in source")
start = j
nxt = d.find(MARK, j + 6 + ln, pec)
end = nxt if nxt > 0 else pec
block = bytearray(d[start:end])
print(f"source record: {start:#x}..{end:#x} len={len(block)}")

# shift bounds + margin by dx, dy (0.01 mm units)
off = 6 + ln
for i in (0, 2):
    struct.pack_into("<H", block, off + i * 2, struct.unpack_from("<H", block, off + i * 2)[0] + int(dx_mm * 100))
for i in (0, 2):
    struct.pack_into("<H", block, off + 8 + i * 2, struct.unpack_from("<H", block, off + 8 + i * 2)[0] + int(dx_mm * 100))
for i in (1, 3):
    struct.pack_into("<H", block, off + i * 2, struct.unpack_from("<H", block, off + i * 2)[0] + int(dy_mm * 100))
for i in (1, 3):
    struct.pack_into("<H", block, off + 8 + i * 2, struct.unpack_from("<H", block, off + 8 + i * 2)[0] + int(dy_mm * 100))

new = d[:end] + bytes(block) + d[end:]
struct.pack_into("<I", new, 8, pec + len(block))
dst.write_bytes(bytes(new))
print(f"wrote {dst} : records now {2}, pes section +{len(block)} bytes, pec -> {pec + len(block)}")
