#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""color_map.py -- PES v9 (#PES0090) 对象元素的线色设置。

机制（实测，见 findings-color.md）：
  1. 头部线程表：u16 count @ thread_table.count_off，随后 count 条记录
        record = CString(catalog) | u24 RGB (big-endian) | u8 0
                 | u32 0x0000000A | CString(name) | CString("EMBROIDERY") | CString("")
     记录区正好止于「对象数 u16」之前；PEC 偏移在文件 +0x08。
  2. 每个元素体 +0x2E（u16） = 线程表下标（0 基）。越界会被夹到 count-1。
  3. 显示颜色：
       - name 是 PE-DESIGN 线色表里的有效色号（如 "5"/"13"/"57"）→ 用线色表颜色，
         此时文件里的 RGB 被忽略（实测把 #FDD9DE 改成 #333333 画布不变）；
       - name 不是有效色号（如 "C1"、""、"999"）→ 直接用记录里的 RGB（实测精确生效）。

用法：
  python color_map.py --list IN.pes
  python color_map.py --in IN.pes --out OUT.pes --colors "#EFE3B9,#B27624,..."
  python color_map.py --in IN.pes --out OUT.pes --elem 3 --color "#FF0000"
"""
import argparse
import struct
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "re2"))
import split_elements as se

U16 = "<H"


# ---------------------------------------------------------------- 线程表
def _read_cstr(d, p):
    ln = d[p]
    s = bytes(d[p + 1:p + 1 + ln])
    return s, p + 1 + ln


def parse_thread_table(d):
    """返回 dict(count_off, count, recs=[(start,end,catalog,rgb,name)], end)。"""
    for off in range(0x40, 0x2000):
        cnt = struct.unpack_from(U16, d, off)[0]
        if not (1 <= cnt <= 64):
            continue
        p = off + 2
        ok = True
        recs = []
        for _ in range(cnt):
            if p + 1 >= len(d):
                ok = False
                break
            st = p
            cat, p = _read_cstr(d, p)
            if not (1 <= len(cat) <= 6) or not all(48 <= c <= 57 for c in cat):
                ok = False
                break
            rgb_off = p
            rgb = bytes(d[p:p + 3]); p += 3
            if d[p] != 0:
                ok = False
                break
            p += 1
            if bytes(d[p:p + 4]) != b"\x0a\x00\x00\x00":
                ok = False
                break
            p += 4
            name, p = _read_cstr(d, p)
            typ, p = _read_cstr(d, p)
            if typ != b"EMBROIDERY":
                ok = False
                break
            empty, p = _read_cstr(d, p)
            if empty:
                ok = False
                break
            recs.append(dict(start=st, end=p, catalog=cat.decode("ascii"),
                             rgb=rgb, rgb_off=rgb_off, name=name.decode("latin-1")))
        if ok:
            return dict(count_off=off, count=cnt, recs=recs, end=p)
    raise ValueError("找不到 #PES0090 线程表")


def make_record(catalog, rgb_hex, name):
    cat = catalog.encode("ascii")
    nm = name.encode("latin-1")
    rgb = bytes.fromhex(rgb_hex)
    return (bytes([len(cat)]) + cat + rgb + b"\x00"
            + b"\x0a\x00\x00\x00" + bytes([len(nm)]) + nm
            + bytes([10]) + b"EMBROIDERY" + b"\x00")


def rebuild_threads(d, colors):
    """把线程表重建成 len(colors) 条，RGB 用 colors[i]，name 用非色号 "C<i>"。
    返回 (新字节, 旧count, 新count, header 增量)。"""
    t = parse_thread_table(d)
    recs = [make_record("%03d" % (800 + i), colors[i], "C%d" % (i + 1))
            for i in range(len(colors))]
    blob = b"".join(recs)
    old_blob_len = t["end"] - (t["count_off"] + 2)
    new = bytearray(d[:t["count_off"]]) + struct.pack(U16, len(colors)) + blob + d[t["end"]:]
    delta = len(blob) - old_blob_len
    pec = struct.unpack_from("<I", d, 8)[0] + delta
    struct.pack_into("<I", new, 8, pec)
    return new, t["count"], len(colors), delta


# ---------------------------------------------------------------- 主流程
def apply_colors(src, dst, colors, ids=None):
    d = bytearray(Path(src).read_bytes())
    if d[:8] != b"#PES0090":
        raise SystemExit("%s 不是 #PES0090" % src)
    new, oc, nc, delta = rebuild_threads(d, colors)
    Path(dst).write_bytes(bytes(new))
    p = se.parse(dst)
    ids = list(range(len(p["elems"]))) if ids is None else ids
    if len(ids) != len(p["elems"]):
        raise SystemExit("元素数 %d != 颜色数 %d" % (len(p["elems"]), len(ids)))
    dd = bytearray(Path(dst).read_bytes())
    for e, cid in zip(p["elems"], ids):
        struct.pack_into(U16, dd, e["body_off"] + 0x2E, cid)
    Path(dst).write_bytes(bytes(dd))
    # 复核
    p2 = se.parse(dst)
    t2 = parse_thread_table(Path(dst).read_bytes())
    got = [struct.unpack_from(U16, Path(dst).read_bytes(), e["body_off"] + 0x2E)[0]
           for e in p2["elems"]]
    print("线程 %d -> %d（header %+d B，PEC=0x%X）；对象数 %d；元素色号 %s"
          % (oc, nc, delta, p2["pec"], p2["count"], got))
    for i, r in enumerate(t2["recs"]):
        print("  T%d cat=%s name=%-3s #%s" % (i, r["catalog"], r["name"], r["rgb"].hex().upper()))
    assert got == ids, (got, ids)
    return t2


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src")
    ap.add_argument("--out", dest="dst")
    ap.add_argument("--colors", help="逗号分隔 #RRGGBB 列表（按元素顺序）")
    ap.add_argument("--elem", type=int, help="只改一个元素时给元素序号")
    ap.add_argument("--color", help="配合 --elem 的 #RRGGBB")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("file", nargs="?", help="位置参数文件（配合 --list）")
    a = ap.parse_args(argv)
    if a.file and not a.src:
        a.src = a.file

    if a.list:
        if not a.src:
            ap.error("--list 需要文件")
        d = Path(a.src).read_bytes()
        t = parse_thread_table(d)
        print("线程表 count_off=0x%X count=%d end=0x%X" % (t["count_off"], t["count"], t["end"]))
        for i, r in enumerate(t["recs"]):
            print("  T%d cat=%s name=%r #%s" % (i, r["catalog"], r["name"], r["rgb"].hex().upper()))
        p = se.parse(a.src)
        print("元素 %d 个：" % len(p["elems"]))
        for e in p["elems"]:
            cid = struct.unpack_from(U16, d, e["body_off"] + 0x2E)[0]
            print("  e%-2d %-14s body=0x%06X color_id=%d" % (e["index"], e["cls"], e["body_off"], cid))
        return 0

    if not a.src or not a.dst:
        ap.error("需要 --in/--out（或 --list）")

    if a.elem is not None:
        p = se.parse(a.src)
        n = len(p["elems"])
        d = Path(a.src).read_bytes()
        t = parse_thread_table(d)
        # 现有线程表 -> 颜色列表（保留 RGB），必要时扩展
        cols = [r["rgb"].hex().upper() for r in t["recs"]]
        while len(cols) < n:
            cols.append("808080")
        if a.color:
            c = a.color.lstrip("#").upper()
            if len(c) != 6:
                raise SystemExit("颜色格式应为 #RRGGBB")
            cols[a.elem] = c
        ids = list(range(n))
        apply_colors(a.src, a.dst, cols, ids)
        return 0

    if not a.colors:
        ap.error("需要 --colors 或 --elem/--color")
    cols = [c.strip().lstrip("#").upper() for c in a.colors.split(",") if c.strip()]
    for c in cols:
        if len(c) != 6:
            raise SystemExit("颜色格式应为 #RRGGBB: %r" % c)
    apply_colors(a.src, a.dst, cols)
    return 0


if __name__ == "__main__":
    sys.exit(main())
