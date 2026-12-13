"""Look for absolute offsets/sizes inside the PES header."""
import struct
import sys
from pathlib import Path

for arg in sys.argv[1:]:
    p = Path(arg)
    d = p.read_bytes()
    pec = struct.unpack("<I", d[8:12])[0]
    MARK = bytes([0xFF, 0xFF, 0x00, 0x00])
    j = d.find(MARK, 12, pec)
    first = j
    print(f"== {p.name} size={len(d):#x} pec={pec:#x} first_block={first:#x}")
    interesting = {pec: "pec_offset", first: "first_block", len(d): "file_size", pec - first: "pes_body_len"}
    for off in range(12, max(first, 0x40)):
        v = struct.unpack_from("<I", d, off)[0]
        if v in interesting:
            print(f"   u32@{off:#06x} = {v:#x}  ({interesting[v]})")
        v2 = struct.unpack_from("<H", d, off)[0]
        if v2 == len(d) - 0:
            pass
