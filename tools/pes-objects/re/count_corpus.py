import struct, sys
from pathlib import Path

MARK = bytes([0xFF, 0xFF, 0x00, 0x00])
OBJ = (b"CEmbCirc", b"CEmbLine", b"CEmbRect", b"CEmbSpecialShape", b"CEmbPunch",
       b"CEmbAText", b"CEmbNText", b"CEmbDText", b"CEmbSText", b"CEmbMText")

rows = []
for root in sys.argv[1:]:
    for p in sorted(Path(root).rglob("*.pes")):
        try:
            d = p.read_bytes()
        except OSError:
            continue
        if not d.startswith(b"#PES") or len(d) < 0x40:
            continue
        pec = struct.unpack("<I", d[8:12])[0]
        n, i = 0, 12
        has_one = False
        while True:
            j = d.find(MARK, i, pec)
            if j < 0:
                break
            ln = struct.unpack_from("<H", d, j + 4)[0]
            name = bytes(d[j + 6:j + 6 + ln])
            if name == b"CEmbOne":
                has_one = True
            if any(name.startswith(t) for t in OBJ):
                n += 1
            i = j + 1
        rows.append((p.name, d[:8].decode(), n, struct.unpack_from("<H", d, 0x2A)[0], has_one))

print(f"{'file':<32}{'ver':<10}{'objs':>5}{'@0x2a':>7}  CEmbOne")
for r in rows:
    flag = "" if r[3] == max(0, r[2] - 1) else "   <-- mismatch"
    print(f"{r[0]:<32}{r[1]:<10}{r[2]:>5}{r[3]:>7}  {r[4]}{flag}")
