"""List every block (marker + ascii name) in a PES file, in order."""
import struct
import sys
from pathlib import Path

MARK = bytes([0xFF, 0xFF, 0x00, 0x00])

for arg in sys.argv[1:]:
    p = Path(arg)
    d = p.read_bytes()
    pec = struct.unpack("<I", d[8:12])[0]
    print(f"== {p.name} size={len(d)} pec={pec:#x} magic={d[:8].decode('ascii','replace')}")
    i = 12
    prev = 12
    while True:
        j = d.find(MARK, i, pec)
        if j < 0:
            break
        ln = struct.unpack_from("<H", d, j + 4)[0]
        name = d[j + 6:j + 6 + ln]
        if 3 <= ln <= 20 and all(32 <= b < 127 for b in name):
            print(f"   {j:#07x} len={ln:<3} {name.decode():<20} body_from={j+6+ln:#07x} gap_before={j-prev}")
            prev = j
            i = j + 6 + ln
            continue
        i = j + 1
    print(f"   end pec={pec:#x} last_gap={pec-prev}")
