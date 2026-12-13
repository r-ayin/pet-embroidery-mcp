"""Byte-diff the leading region of two PES files; print offsets where u16/u32 look like counts."""
import struct
import sys
from pathlib import Path

a = Path(sys.argv[1]).read_bytes()
b = Path(sys.argv[2]).read_bytes()
n = min(len(a), len(b), int(sys.argv[3], 0))
print(f"{Path(sys.argv[1]).name} vs {Path(sys.argv[2]).name} over {n:#x} bytes")
for off in range(0, n - 1, 2):
    va = struct.unpack_from("<H", a, off)[0]
    vb = struct.unpack_from("<H", b, off)[0]
    if va != vb:
        print(f"  {off:#06x}  u16 {va:<6} vs {vb:<6}   (i16 {struct.unpack_from('<h',a,off)[0]} vs {struct.unpack_from('<h',b,off)[0]})")
