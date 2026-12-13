"""Graft a v6 design's PEC onto a v9 sample's object section (template bootstrap)."""
import struct
import sys
from pathlib import Path

sample, design, out = (Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
s = sample.read_bytes()
d = design.read_bytes()
s_pec = struct.unpack("<I", s[8:12])[0]
d_pec = struct.unpack("<I", d[8:12])[0]
head = bytearray(s[:s_pec])
pec = d[d_pec:]
new = head + pec
struct.pack_into("<I", new, 8, len(head))
# PEC start refs also live in the PEC preamble? keep ours as-is
out.write_bytes(bytes(new))
print(f"sample pes_section={s_pec} design pec={len(pec)} -> out={len(new)} bytes, pec_offset={len(head)}")
