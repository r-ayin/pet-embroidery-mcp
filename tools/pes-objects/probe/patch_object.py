"""Clone a sample PES and change only its object-record geometry."""
import struct
import sys
from pathlib import Path

src, dst, mode = sys.argv[1], sys.argv[2], sys.argv[3]
d = bytearray(Path(src).read_bytes())
MARK = b"\xff\xff\x00\x00"
pec = struct.unpack("<I", d[8:12])[0]
i = 12
patched = 0
while True:
    j = d.find(MARK, i, pec)
    if j < 0:
        break
    ln = struct.unpack_from("<H", d, j + 4)[0]
    name = bytes(d[j + 6:j + 6 + ln])
    s = j + 6 + ln
    if name.startswith(b"CEmb"):
        if mode == "scale":
            # grow bounds and margin 1.6x around the centre
            bb = struct.unpack_from("<4H", d, s)
            mg = struct.unpack_from("<4H", d, s + 8)
            def grow(v, anchor):
                return max(0, min(65535, int(round(anchor + (v - anchor) * 1.6))))
            cx = (bb[0] + bb[2]) // 2
            cy = (bb[1] + bb[3]) // 2
            new_bb = (grow(bb[0], cx), grow(bb[1], cy), grow(bb[2], cx), grow(bb[3], cy))
            new_mg = (grow(mg[0], cx), grow(mg[1], cy), grow(mg[2], cx), grow(mg[3], cy))
            struct.pack_into("<4H", d, s, *new_bb)
            struct.pack_into("<4H", d, s + 8, *new_mg)
        elif mode == "rename":
            d[j + 6:j + 6 + ln] = b"CEmbFoo" + b"X" * (ln - 8)
        elif mode == "badlen":
            struct.pack_into("<H", d, j + 4, 0x3FFF)
        patched += 1
        i = s
        continue
    i = j + 1
Path(dst).write_bytes(bytes(d))
print(f"{Path(dst).name}: patched {patched} object record(s) mode={mode}")
