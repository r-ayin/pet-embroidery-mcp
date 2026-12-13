"""Dump the fixed 60-byte CEmbOne block for several files and diff the fields."""
import struct
import sys
from pathlib import Path

MARK = bytes([0xFF, 0xFF, 0x00, 0x00])

def find_one(d, pec):
    i = 12
    while True:
        j = d.find(MARK, i, pec)
        if j < 0:
            return None
        ln = struct.unpack_from("<H", d, j + 4)[0]
        if bytes(d[j + 6:j + 6 + ln]) == b"CEmbOne":
            return j + 6 + ln
        i = j + 1

for arg in sys.argv[1:]:
    p = Path(arg)
    d = p.read_bytes()
    pec = struct.unpack("<I", d[8:12])[0]
    off = find_one(d, pec)
    if off is None:
        print(f"{p.name}: no CEmbOne"); continue
    body = d[off:off + 60]
    u16 = struct.unpack("<30H", body)
    f32 = struct.unpack("<15f", body)
    print(f"{p.name:<30} @{off:#07x} u16={u16}")
    print(f"{'':30} f32={[round(v,4) for v in f32]}")
