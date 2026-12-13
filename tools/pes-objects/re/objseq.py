"""Find u16 lanes in the object property block whose values follow the record order."""
import struct
import sys
from pathlib import Path

MARK = bytes([0xFF, 0xFF, 0x00, 0x00])

def records(d, pec):
    out = []
    i = 12
    while True:
        j = d.find(MARK, i, pec)
        if j < 0:
            return out
        ln = struct.unpack_from("<H", d, j + 4)[0]
        name = bytes(d[j + 6:j + 6 + ln])
        if 3 <= ln <= 20 and all(32 <= b < 127 for b in name):
            s = j + 6 + ln
            nxt = d.find(MARK, s, pec)
            out.append((name.decode(), d[s:(nxt if nxt > 0 else pec)]))
            i = s
        else:
            i = j + 1

for arg in sys.argv[1:]:
    p = Path(arg)
    d = p.read_bytes()
    pec = struct.unpack("<I", d[8:12])[0]
    recs = records(d, pec)
    if len(recs) < 2:
        continue
    print(f"== {p.name}  records={len(recs)}  {[r[0] for r in recs]}")
    minlen = min(len(r[1]) for r in recs)
    for off in range(0x30, min(minlen, 0x144) - 1, 2):
        vals = [struct.unpack_from("<H", r[1], off)[0] for r in recs]
        if len(set(vals)) == len(vals) and max(vals) <= 64:
            print(f"   +0x{off:03x}: {vals}")
