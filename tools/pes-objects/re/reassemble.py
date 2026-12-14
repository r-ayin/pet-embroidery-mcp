"""Reassemble a v9 PES from parsed parts and report byte equality with the source."""
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import synthesize as syn

src = Path(sys.argv[1]); dst = Path(sys.argv[2])
d = src.read_bytes()
pec = struct.unpack("<I", d[8:12])[0]
named = syn.named_blocks(d, pec)
first = named[0][1]
n = struct.unpack_from("<H", d, first - 2)[0]
head = d[:first - 2]
table_len = 12 * n
table_start = d.find(b"\x00" * 0, 0, 0) if False else None
# object table sits right before the PEC start
table_start = pec - table_len
if table_start < first:
    print(f"table_len={table_len} does not fit; named blocks={[b[0] for b in named]}")
    raise SystemExit(1)
body = d[first:table_start]
table = d[table_start:pec]
out = bytearray(head + struct.pack("<H", n) + body + table + d[pec:])
struct.pack_into("<I", out, 8, len(head) + 2 + len(body) + len(table))
print(f"N={n} head={len(head)} blocks={len(body)} table={len(table)} pec_len={len(d)-pec}")
print("byte-identical:", bytes(out) == d)
if bytes(out) != d:
    for i in range(min(len(out), len(d))):
        if out[i] != d[i]:
            print(f"first diff at {i:#06x}: {out[i]:#04x} vs {d[i]:#04x}")
            break
dst.write_bytes(bytes(out))
