"""Find a header field whose offset is a fixed distance before the first object block
and whose value matches the number of object blocks (or count-1 / count+1)."""
import struct
import sys
from collections import defaultdict
from pathlib import Path

MARK = bytes([0xFF, 0xFF, 0x00, 0x00])

def analyse(p):
    d = p.read_bytes()
    if not d.startswith(b"#PES") or len(d) < 0x40:
        return None
    pec = struct.unpack("<I", d[8:12])[0]
    blocks, i = [], 12
    while True:
        j = d.find(MARK, i, pec)
        if j < 0:
            break
        ln = struct.unpack_from("<H", d, j + 4)[0]
        name = d[j + 6:j + 6 + ln]
        if 3 <= ln <= 20 and all(32 <= b < 127 for b in name):
            blocks.append((j, name.decode()))
            i = j + 6 + ln
        else:
            i = j + 1
    if not blocks:
        return None
    return d, pec, blocks

files = []
for root in sys.argv[1:]:
    files.extend(sorted(Path(root).rglob("*.pes")))

data = []
for p in files:
    try:
        r = analyse(p)
    except OSError:
        continue
    if r:
        data.append((p.name, *r))
print(f"files with blocks: {len(data)}")

best = []
for k in range(2, 48, 2):
    for delta in (-1, 0, 1):
        ok = 0
        for name, d, pec, blocks in data:
            first = blocks[0][0]
            off = first - k
            if off < 12:
                continue
            val = struct.unpack_from("<H", d, off)[0]
            if val == len(blocks) + delta:
                ok += 1
        if ok == len(data):
            best.append((k, delta))
print("perfect matches (distance before first block, delta):", best)

for k, delta in best:
    print(f"\n== candidate: u16 at first_block-{k}, value = blocks{'+' if delta>=0 else ''}{delta}")
    for name, d, pec, blocks in data[:12]:
        off = blocks[0][0] - k
        print(f"   {name:<28} blocks={len(blocks):<2} value={struct.unpack_from('<H', d, off)[0]:<3} off={off:#06x}")
