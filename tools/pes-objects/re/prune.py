"""Keep only the first N objects of a valid v9 file."""
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import synthesize as syn

src, dst, keep = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
d = src.read_bytes()
pec = struct.unpack("<I", d[8:12])[0]
named = syn.named_blocks(d, pec)
first = named[0][1]
n = struct.unpack_from("<H", d, first - 2)[0]
head = d[:first - 2]
tbl_start = pec - 12 * n
table = d[tbl_start:pec]
end = named[keep][1] if keep < len(named) else tbl_start
kept_blocks = d[first:end]
kept_table = table[:12 * keep]
out = bytearray(head + struct.pack("<H", keep) + kept_blocks + kept_table + d[pec:])
struct.pack_into("<I", out, 8, len(head) + 2 + len(kept_blocks) + len(kept_table))
dst.write_bytes(bytes(out))
print(dst.name, "N", n, "->", keep, "blocks", end - first, "table", len(kept_table), "total", len(out))