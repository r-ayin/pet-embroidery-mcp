#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""move_circles.py -- 把 MotifOffset 的 4 个 CEmbCirc 平移到指定设计坐标 (0.1mm)。

只改元素体内部的 bbox1/bbox2（可选同时改仿射平移），count / tag / 体长全部不变，
其余字节一字不动。

    python move_circles.py IN.pes OUT.pes --targets 100,100 300,100 100,300 300,300 --mode bbox
"""
import argparse
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import split_elements as se


def design_center(bbox, aff):
    m0, m1, m2, m3, m4, m5 = aff
    xs = [m0 * x + m2 * y + m4 for x in (bbox[0], bbox[2]) for y in (bbox[1], bbox[3])]
    ys = [m1 * x + m3 * y + m5 for x in (bbox[0], bbox[2]) for y in (bbox[1], bbox[3])]
    return (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src"); ap.add_argument("dst")
    ap.add_argument("--targets", nargs="+", required=True, help="x,y in 0.1mm")
    ap.add_argument("--mode", default="bbox", choices=("bbox", "affine", "both"))
    ap.add_argument("--scale", type=float, default=1.0, help="圆直径缩放（1.0=不变）")
    a = ap.parse_args()

    p = se.parse(a.src)
    d = bytearray(p["data"])
    targets = [tuple(float(v) for v in t.split(",")) for t in a.targets]
    if len(targets) != len(p["elems"]):
        raise SystemExit("targets 数 %d != 元素数 %d" % (len(targets), len(p["elems"])))

    # 先读出所有仿射/bbox
    info = []
    for e in p["elems"]:
        bs = e["body_off"]
        bb = struct.unpack_from("<8h", d, bs)
        aff = struct.unpack_from("<6f", d, bs + 0x10)
        info.append(dict(bb=bb, aff=aff, b1=bb[0:4], b2=bb[4:8]))

    report = []
    for i, e in enumerate(p["elems"]):
        bs = e["body_off"]
        bb = info[i]["bb"]; aff = info[i]["aff"]
        b1 = list(info[i]["b1"]); b2 = list(info[i]["b2"])
        m0, m1, m2, m3, m4, m5 = aff
        cx, cy = design_center(b1, aff)
        tx, ty = targets[i]
        dx, dy = tx - cx, ty - cy
        # 目标：中心落到 tx,ty
        if a.mode in ("bbox", "both"):
            ox = int(round(dx / m0)); oy = int(round(dy / m3))
            b1 = [b1[0] + ox, b1[1] + oy, b1[2] + ox, b1[3] + oy]
            b2 = [b2[0] + ox, b2[1] + oy, b2[2] + ox, b2[3] + oy]
            struct.pack_into("<8h", d, bs, *b1, *b2)
            report.append("e%d bbox 平移 obj=(%+d,%+d) 设计=(%+d,%+d)" % (i, ox, oy, dx, dy))
        if a.mode in ("affine", "both"):
            ax = int(round(dx)) if a.mode == "both" else dx
            ay = int(round(dy)) if a.mode == "both" else dy
            struct.pack_into("<6f", d, bs + 0x10, m0, m1, m2, m3, m4 + ax, m5 + ay)
            report.append("e%d affine m4,m5 %+.3f,%+.3f" % (i, ax, ay))
        # 校验新中心
        bb2 = struct.unpack_from("<8h", d, bs)
        aff2 = struct.unpack_from("<6f", d, bs + 0x10)
        ncx, ncy = design_center(bb2[0:4], aff2)
        report[-1] += "  -> 新中心 (%.1f, %.1f) 目标 (%.0f,%.0f)" % (ncx, ncy, tx, ty)

    out = bytes(d)
    Path(a.dst).write_bytes(out)

    # 结构自检：元素切分不变、体长不变、其余字节不变
    q = se.parse(a.dst)
    assert q["count"] == p["count"]
    assert [e["body_len"] for e in q["elems"]] == [e["body_len"] for e in p["elems"]]
    assert len(out) == len(p["data"])
    blob, same = se.reassemble(q)
    print("写入 %s  %d B (原件 %d B)" % (a.dst, len(out), len(p["data"])))
    for r in report:
        print("  " + r)
    print("结构自检: count=%d 体长序列不变=%s 拼回逐字节一致=%s"
          % (q["count"], True, same))
    print("改动字节数:", sum(1 for i in range(len(out)) if out[i] != p["data"][i]))
    for i, e in enumerate(p["elems"]):
        s, t = e["body_off"], e["end"]
        ch = [k for k in range(s, t) if out[k] != p["data"][k]]
        if ch:
            print("   元素 %d 改动 %d 字节: %#x..%#x" % (i, len(ch), min(ch), max(ch)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
