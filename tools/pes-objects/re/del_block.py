"""Delete the Nth object block from a PES file and fix the PEC offset."""
import struct
import sys
from pathlib import Path

MARK = bytes([0xFF, 0xFF, 0x00, 0x00])
src, dst, idx = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])

d = bytearray(src.read_bytes())
pec = struct.unpack("<I", d[8:12])[0]
blocks, i = [], 12
while True:
    j = d.find(MARK, i, pec)
    if j < 0:
        break
    ln = struct.unpack_from("<H", d, j + 4)[0]
    name = d[j + 6:j + 6 + ln]
    if 3 <= ln <= 20 and all(32 <= b < 127 for b in name):
        s = j + 6 + ln
        nxt = d.find(MARK, s, pec)
        blocks.append((j, nxt if nxt > 0 else pec, name.decode()))
        i = s
    else:
        i = j + 1

print("blocks:", [(hex(a), hex(b), n) for a, b, n in blocks])
start, end, name = blocks[idx]
new = d[:start] + d[end:]
struct.pack_into("<I", new, 8, pec - (end - start))
dst.write_bytes(bytes(new))
print(f"removed {name} [{start:#x}:{end:#x}] {end-start} bytes -> {len(new)} bytes")
