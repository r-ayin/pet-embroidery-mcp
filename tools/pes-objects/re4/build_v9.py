#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_v9.py -- 把我们管线产出的设计（kiss-v6-final.pes，8 色块）装进 #PES0090 (v9) 容器。

结构（沿用 re3/build_shape_pes.py 已跑通的公式）：
    [模板头 0..count_off)][u16 N][N 个 CEmbLine 元素][残块 16+24N][对象表 12N][模板 PEC]
元素体 = 0x142 定长头（取自模板 CEmbLine，改 bbox/仿射/派生计数）+ u16 n + n*14 点组

用法:
    python build_v9.py --out x.pes --budget 800 --mode uniform --order nn --place affine
"""
import argparse
import struct
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "re2"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "re3"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "re4"))

import design_lib as dl
import split_elements as se
import build_shape_pes as bsp

TEMPLATE = os.environ.get("V9_TEMPLATE", "StemAndCandlewick_Sample.pes")
HEADER_LEN = 0x142
COUNT_OFF = 0x142
GROUP_LEN = 14
NEW_TAG = 0xFFFF
REF_TAG = 0x8001
CLS = "CEmbLine"
ATTR_CNT_OFF1 = 0x12E
ATTR_CNT_OFF2 = 0x13A

# 模板内容区（design 坐标 0.1mm）：x 583..1421, y 527..1436（= 58.3..142.1 x 52.7..143.6 mm）
TEMPLATE_BOX = (583, 527, 1421, 1436)


def target_offset(design_box, target_box=TEMPLATE_BOX):
    """把 design_box 中心对到 target_box 中心，返回整数平移 (tx, ty)。"""
    dx0, dy0, dx1, dy1 = design_box
    tx0, ty0, tx1, ty1 = target_box
    cx = (dx0 + dx1) / 2.0
    cy = (dy0 + dy1) / 2.0
    tx = (tx0 + tx1) / 2.0
    ty = (ty0 + ty1) / 2.0
    return int(round(tx - cx)), int(round(ty - cy))


def build_element(first, attr, pts, delta, place, offset, margin=8):
    """pts = 局部点列（若 place=abs，则已是设计坐标）。"""
    if first:
        head = struct.pack("<HHH", NEW_TAG, 0, len(CLS)) + CLS.encode("ascii")
    else:
        head = struct.pack("<H", REF_TAG)
    body = bytearray(attr)
    ox, oy = (offset if place == "affine" else (0, 0))
    xs = [x + ox for x, y in pts]
    ys = [y + oy for x, y in pts]
    x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
    struct.pack_into("<8h", body, 0, x0, y0, x1, y1,
                     x0 - margin, y0 - margin, x1 + margin, y1 + margin)
    struct.pack_into("<6f", body, 0x10, 1.0, 0.0, 0.0, 1.0, float(ox), float(oy))
    n = len(pts)
    struct.pack_into("<H", body, ATTR_CNT_OFF1, (n - delta) & 0xFFFF)
    struct.pack_into("<H", body, ATTR_CNT_OFF2, (n - delta) & 0xFFFF)
    body += struct.pack("<H", n)
    for x, y in pts:
        body += struct.pack("<6hH", x, y, 0, 0, 0, 0, 0)
    return head + bytes(body), (x0, y0, x1, y1)


def build_tail(nobj):
    out = bytearray(16)
    for i in range(nobj):
        for item in (0, 2, 1):
            out += struct.pack("<III", i, item, 1)
    return bytes(out)


def selfcheck(path, ns, delta):
    p = se.parse(path)
    d = p["data"]
    ok = True
    rep = []

    def chk(cond, label, detail=""):
        nonlocal ok
        ok = ok and bool(cond)
        rep.append("  [%s] %s%s" % ("OK" if cond else "FAIL", label,
                                    ("  " + detail) if detail else ""))
    n = len(ns)
    chk(p["count"] == n, "count == %d" % n, "实际 %d" % p["count"])
    chk(len(p["elems"]) == n, "元素数 == %d" % n, "实际 %d" % len(p["elems"]))
    chk(all(e["cls"] == CLS for e in p["elems"]), "全部元素类 = " + CLS)
    bad = []
    for i, e in enumerate(p["elems"]):
        want = HEADER_LEN + 2 + GROUP_LEN * ns[i]
        if e["body_len"] != want or e["n_points"] != ns[i]:
            bad.append("e%d len=%d(want %d) n=%s(want %d)"
                       % (i, e["body_len"], want, e["n_points"], ns[i]))
    chk(not bad, "体长 == 0x142+2+14n", "; ".join(bad))
    badc = []
    for i, e in enumerate(p["elems"]):
        want = (ns[i] - delta) & 0xFFFF
        for off in (ATTR_CNT_OFF1, ATTR_CNT_OFF2):
            got = struct.unpack_from("<H", d, e["body_off"] + off)[0]
            if got != want:
                badc.append("e%d@0x%X=%d(want %d)" % (i, off, got, want))
    chk(not badc, "派生计数 0x12E/0x13A == n-%d" % delta, "; ".join(badc))
    a, b = p["residual"]
    chk(b - a == 16 + 24 * n, "残块 == 16+24N", "%d (want %d)" % (b - a, 16 + 24 * n))
    chk(p["tail_end"] + (b - a) == p["table_start"], "末元素+残块 == 表起点",
        "0x%X+%d vs 0x%X" % (p["tail_end"], b - a, p["table_start"]))
    chk(p["table_start"] == p["pec"] - 12 * n, "表起 == PEC-12N",
        "0x%X vs 0x%X" % (p["table_start"], p["pec"] - 12 * n))
    rows_ok = True
    rb = p["tail_end"] + 16
    for i in range(n):
        for k, item in enumerate((0, 2, 1)):
            row = struct.unpack_from("<III", d, rb + 12 * (3 * i + k))
            if row != (i, item, 1):
                rows_ok = False
                rep.append("  [FAIL] row %d = %s" % (3 * i + k, row))
    chk(rows_ok, "对象表 == N*3 行 (id,0/2/1,1)")
    blob, same = se.reassemble(p)
    chk(same, "拼回逐字节一致", "%d B" % len(blob))
    pf = struct.unpack_from("<I", d, 8)[0]
    chk(pf == p["pec"] and pf < len(d), "头部 PEC 偏移自洽", "0x%X / %d B" % (pf, len(d)))
    return ok, rep


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=dl.SRC)
    ap.add_argument("--template", default=TEMPLATE)
    ap.add_argument("--out", required=True)
    ap.add_argument("--budget", type=int, default=800)
    ap.add_argument("--mode", default="uniform", choices=("uniform", "dp"))
    ap.add_argument("--order", default="nn", choices=("nn", "seq"))
    ap.add_argument("--place", default="affine", choices=("affine", "abs"))
    ap.add_argument("--margin", type=int, default=8)
    ap.add_argument("--preview", default=None)
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)

    header, attr, pec_blob, delta = bsp.load_template(a.template)
    blocks, pat = dl.load_blocks(a.src)
    dbox = dl.design_bbox(blocks)
    tx, ty = target_offset(dbox)
    if not a.quiet:
        print("模板      : %s  (delta=%d)" % (a.template, delta))
        print("源设计    : %s" % a.src)
        print("设计 bbox : %d..%d x %d..%d  (%.1f x %.1f mm)"
              % (dbox[0], dbox[2], dbox[1], dbox[3],
                 (dbox[2] - dbox[0]) / 10.0, (dbox[3] - dbox[1]) / 10.0))
        print("平移      : (%d, %d) = (%.1f, %.1f) mm  -> 设计落在 %d..%d x %d..%d mm"
              % (tx, ty, tx / 10.0, ty / 10.0,
                 (dbox[0] + tx) / 10.0, (dbox[2] + tx) / 10.0,
                 (dbox[1] + ty) / 10.0, (dbox[3] + ty) / 10.0))

    out = bytearray(header)
    out += struct.pack("<H", len(blocks))
    ns = []
    boxes = []
    preview_paths = []
    for i, blk in enumerate(blocks):
        pts = dl.make_path(blk["runs"], a.budget, a.mode, a.order)
        if a.place == "abs":
            pts = [(x + tx, y + ty) for x, y in pts]
        ns.append(len(pts))
        el, box = build_element(i == 0, attr, pts, delta, a.place, (tx, ty), a.margin)
        out += el
        boxes.append(box)
        preview_paths.append((blk["color"], [(x + tx, y + ty) for x, y in pts]))
    out += build_tail(len(blocks))
    pec_off = len(out)
    out += pec_blob
    struct.pack_into("<I", out, 8, pec_off)
    Path(a.out).write_bytes(bytes(out))

    if not a.quiet:
        print("输出      : %s  (%d B, PEC=0x%X)" % (a.out, len(out), pec_off))
        print("对象 N    : %d   点数 %s  合计 %d" % (len(ns), ns, sum(ns)))
        for i, (b, n) in enumerate(zip(boxes, ns)):
            print("  e%d %-12s n=%3d  bbox %.1f..%.1f x %.1f..%.1f mm"
                  % (i, blocks[i]["name"], n, b[0] / 10.0, b[2] / 10.0,
                     b[1] / 10.0, b[3] / 10.0))
    ok, rep = selfcheck(a.out, ns, delta)
    if not a.quiet:
        print("自检:")
        for r in rep:
            print(r)
    print("SELFCHECK %s" % ("PASS" if ok else "FAIL"))
    if a.preview:
        dl.render(preview_paths, a.preview)
        print("preview   : %s" % a.preview)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
