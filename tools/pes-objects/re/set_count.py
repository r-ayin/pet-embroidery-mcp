import struct, sys
from pathlib import Path

src, dst, val = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
d = bytearray(src.read_bytes())
old = struct.unpack_from("<H", d, 0x2A)[0]
struct.pack_into("<H", d, 0x2A, val)
dst.write_bytes(bytes(d))
print(f"{dst.name}: u16@0x2a {old} -> {val}")
