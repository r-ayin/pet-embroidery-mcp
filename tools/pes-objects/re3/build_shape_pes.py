#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_shape_pes.py -- 生成「我们自己的几何」的 #PES0090 (PES v9) 文件。

结构（实测口径，详见 findings-generator.md）：

    [模板头 0 .. count_off)][u16 N][N 个元素][残块 16+24N][对象表 12N][模板 PEC]

元素：
    tag 0xFFFF + u16 schema=0 + u16 namelen + 类名      # 首个对象（注册新类 CEmbLine）
    tag 0x8001                                          # 后续对象（引用第 1 个类）
    体 = 0x142 字节定长头（从模板 CEmbLine 复制，改写 bbox/仿射）
         + u16 n + n * 14 字节点组 (i16 x, y, h1x, h1y, h2x, h2y, u16 flag)

    注意：定长头 +0x12E / +0x13A 两个 u16 是点数派生字段，必须写 n-delta
         （delta 从模板元素反推；candlewick 线=2）。漏写会让 PE-DESIGN
         打开时 CRT Runtime Error 崩溃（窗口标题仍显示文件名）。

残块/对象表：同一条 12 字节行序列，被 split_elements 按 12*N 切开：
    16 * 0x00 + N * 3 行 (u32 object_id, u32 item, u32 1)，item 依次 0,2,1

用法：
    python build_shape_pes.py --template StemAndCandlewick_Sample.pes --out a.pes \
        --shape rect --size 40x25 --pos 100,100
    python build_shape_pes.py --template StemAndCandlewick_Sample.pes --out b.pes \
        --points "0,0;40,0;40,25;0,25;0,0" --pos 78,95 \
        --points "0,0;20,20;40,0" --pos 122,95
    python build_shape_pes.py --template StemAndCandlewick_Sample.pes --out c.pes \
        --shape curve --n 200 --size 60x16 --pos 100,100
"""
import argparse
import json
import math
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "re2"))
import split_elements as se

HEADER_LEN = 0x142
COUNT_OFF = 0x142
GROUP_LEN = 14
NEW_TAG = 0xFFFF
REF_TAG = 0x8001
CLS_NAME = "CEmbLine"
# 0x12E / 0x13A 两处 u16 是「点数派生字段」：CEmbLine（candlewick/stem 线）实测 = n-2，
# 不改会导致 PE-DESIGN 打开时 CRT Runtime Error 崩溃（t4a 实测）。
ATTR_CNT_OFF1 = 0x12E
ATTR_CNT_OFF2 = 0x13A
ATTR_CNT_DELTA = 2      # 缺省回退值；实际 delta 从模板元素反推（见 load_template）


# ---------------------------------------------------------------- 模板
def load_template(path):
    """解析模板，返回 (header_bytes, attr_header, pec_blob, attr_delta)。

    header_bytes = 模板 0 .. count_off（含 #PES0090、四个变长节、线程表）
    attr_header  = 模板第一条 CEmbLine 的 0x142 字节属性头
    pec_blob     = 模板 PEC 段（原样追加）
    attr_delta   = 模板元素 n - 属性头 0x12E 值（该字段 = n - delta，delta 随线型不同：
                   candlewick/Stem n-2，Gradation 渐变线 n-1）
    """
    p = se.parse(path)
    d = p["data"]
    attr = None
    attr_delta = None
    for e in p["elems"]:
        if e["cls"] == CLS_NAME:
            attr = d[e["body_off"]:e["body_off"] + HEADER_LEN]
            n = struct.unpack_from("<H", d, e["body_off"] + COUNT_OFF)[0]
            v = struct.unpack_from("<H", attr, ATTR_CNT_OFF1)[0]
            if 0 <= n - v <= 8:
                attr_delta = n - v
            break
    if attr is None:
        raise SystemExit("模板 %s 里没有 %s 元素，无法取属性头" % (path, CLS_NAME))
    if attr_delta is None:
        attr_delta = ATTR_CNT_DELTA
    return bytes(p["header"]), bytes(attr), bytes(d[p["pec"]:]), attr_delta


# ---------------------------------------------------------------- 点集
def mm_to_unit(v):
    return int(round(float(v) * 10.0))


def parse_points(s):
    """mm 字符串 "x,y;x,y" -> 单位 0.1mm 的 (float, float) 列表（未取整）。"""
    pts = []
    for chunk in s.split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        xy = chunk.split(",")
        if len(xy) != 2:
            raise SystemExit("点格式错误: %r" % chunk)
        pts.append((float(xy[0]), float(xy[1])))
    if len(pts) < 2:
        raise SystemExit("折线至少 2 个点: %r" % s)
    return pts


def shape_points(kind, size, n):
    """生成测试轮廓（mm）。size=(w,h) 单位 mm。返回 [(x_mm, y_mm)]。"""
    w, h = size
    if kind == "rect":
        hw, hh = w / 2.0, h / 2.0
        return [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh), (-hw, -hh)]
    if kind == "star":
        r = min(w, h) / 2.0
        r2 = r * 0.42
        pts = []
        for i in range(10):
            ang = math.pi / 2.0 + i * math.pi / 5.0
            rad = r if i % 2 == 0 else r2
            pts.append((rad * math.cos(ang), rad * math.sin(ang)))
        pts.append(pts[0])
        return pts
    if kind == "zigzag":
        pts = []
        for i in range(n):
            x = -w / 2.0 + w * i / float(n - 1 if n > 1 else 1)
            y = (h / 2.0) if i % 2 else (-h / 2.0)
            pts.append((x, y))
        return pts
    if kind == "curve":
        pts = []
        for i in range(n):
            t = i / float(n - 1 if n > 1 else 1)
            x = -w / 2.0 + w * t
            y = (h / 2.0) * math.sin(t * 2.0 * math.pi)
            pts.append((x, y))
        return pts
    raise SystemExit("未知 shape: %s" % kind)


def center_to(pts, pos):
    """把点集 bbox 中心平移到 pos（mm）。返回单位 0.1mm 的 int 点列。"""
    xs = [x for x, y in pts]
    ys = [y for x, y in pts]
    cx = (min(xs) + max(xs)) / 2.0
    cy = (min(ys) + max(ys)) / 2.0
    out = []
    for x, y in pts:
        ux = mm_to_unit(x - cx + pos[0])
        uy = mm_to_unit(y - cy + pos[1])
        out.append((ux, uy))
    return out


# ---------------------------------------------------------------- 组装
def build_element(first, attr, pts, delta):
    """元素字节：tag(+类名) + 体（0x142 头 + u16 n + n*14）。"""
    if first:
        head = struct.pack("<HHH", NEW_TAG, 0, len(CLS_NAME)) + CLS_NAME.encode("ascii")
    else:
        head = struct.pack("<H", REF_TAG)
    body = bytearray(attr)
    xs = [x for x, y in pts]
    ys = [y for x, y in pts]
    box = (min(xs), min(ys), max(xs), max(ys))
    struct.pack_into("<8h", body, 0, box[0], box[1], box[2], box[3],
                     box[0], box[1], box[2], box[3])
    struct.pack_into("<6f", body, 0x10, 1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    struct.pack_into("<H", body, ATTR_CNT_OFF1, (len(pts) - delta) & 0xFFFF)
    struct.pack_into("<H", body, ATTR_CNT_OFF2, (len(pts) - delta) & 0xFFFF)
    body += struct.pack("<H", len(pts))
    for x, y in pts:
        body += struct.pack("<6hH", x, y, 0, 0, 0, 0, 0)
    return head + bytes(body)


def build_tail(nobj):
    """16 字节 0x00 + 每对象 3 行 (id, item, 1)，item 依次 0,2,1。"""
    out = bytearray(16)
    for i in range(nobj):
        for item in (0, 2, 1):
            out += struct.pack("<III", i, item, 1)
    return bytes(out)


def build(template, lines, out_path, attr_from=None):
    header, attr, pec_blob, delta = load_template(template)
    if attr_from and attr_from != template:
        header2, attr2, pec2, delta = load_template(attr_from)
        attr = attr2
    out = bytearray(header)
    out += struct.pack("<H", len(lines))
    for i, pts in enumerate(lines):
        out += build_element(i == 0, attr, pts, delta)
    out += build_tail(len(lines))
    pec_off = len(out)
    out += pec_blob
    struct.pack_into("<I", out, 8, pec_off)
    Path(out_path).write_bytes(bytes(out))
    return bytes(out), pec_off, delta


# ---------------------------------------------------------------- 自检
def selfcheck(out_path, expect_ns, delta=ATTR_CNT_DELTA):
    """用 split_elements 反解，逐项核对公式。返回 (ok, report_lines)。"""
    lines = []
    ok = True

    def check(cond, label, detail=""):
        nonlocal ok
        ok = ok and bool(cond)
        lines.append("  [%s] %s%s" % ("OK" if cond else "FAIL", label,
                                      ("  " + detail) if detail else ""))

    p = se.parse(out_path)
    d = p["data"]
    n = len(expect_ns)
    check(p["count"] == n, "count == %d" % n, "实际 %d" % p["count"])
    check(len(p["elems"]) == n, "元素数 == %d" % n, "实际 %d" % len(p["elems"]))
    check(all(e["cls"] == CLS_NAME for e in p["elems"]), "全部元素类 = " + CLS_NAME)
    bad = []
    for i, e in enumerate(p["elems"]):
        want = HEADER_LEN + 2 + GROUP_LEN * expect_ns[i]
        if e["body_len"] != want or e["n_points"] != expect_ns[i]:
            bad.append("e%d len=%d(want %d) n=%s(want %d)"
                       % (i, e["body_len"], want, e["n_points"], expect_ns[i]))
    check(not bad, "体长 == 0x142+2+14n", ("; ".join(bad)) if bad else "")
    bad_cnt = []
    for i, e in enumerate(p["elems"]):
        want = (expect_ns[i] - delta) & 0xFFFF
        for off in (ATTR_CNT_OFF1, ATTR_CNT_OFF2):
            got = struct.unpack_from("<H", d, e["body_off"] + off)[0]
            if got != want:
                bad_cnt.append("e%d@0x%X=%d(want %d)" % (i, off, got, want))
    check(not bad_cnt, "属性头 0x12E/0x13A == n-%d" % delta,
          ("; ".join(bad_cnt)) if bad_cnt else "")
    a, b = p["residual"]
    check(b - a == 16 + 24 * n, "残块 == 16+24N", "实际 %d (want %d)" % (b - a, 16 + 24 * n))
    check(p["tail_end"] + (b - a) == p["table_start"], "末元素+残块 == 表起点",
          "0x%X+%d vs 0x%X" % (p["tail_end"], b - a, p["table_start"]))
    check(p["table_start"] == p["pec"] - 12 * n, "表起 == PEC-12N",
          "0x%X vs 0x%X" % (p["table_start"], p["pec"] - 12 * n))
    ok_rows = True
    # 3N 行从残块起点（16 字节 0x00 之后）开始，split_elements 只把最后 N 行当「对象表」
    row_base = p["tail_end"] + 16
    check(p["tail_end"] + 16 + 36 * n == p["pec"], "残块+表 == PEC",
          "0x%X+%d vs 0x%X" % (row_base, 36 * n, p["pec"]))
    for i in range(n):
        for k, item in enumerate((0, 2, 1)):
            row = struct.unpack_from("<III", d, row_base + 12 * (3 * i + k))
            if row != (i, item, 1):
                ok_rows = False
                lines.append("  [FAIL] 对象表行 %d = %s (want %s)" % (3 * i + k, row, (i, item, 1)))
    check(ok_rows, "对象表 == N*3 行 (id,0/2/1,1)", "")
    blob, same = se.reassemble(p)
    check(same, "拼回逐字节一致", "%d B" % len(blob))
    pec_field = struct.unpack_from("<I", d, 8)[0]
    check(pec_field == p["pec"] and pec_field < len(d), "头部 PEC 偏移自洽",
          "0x%X / file %d B" % (pec_field, len(d)))
    return ok, lines


# ---------------------------------------------------------------- CLI
def main(argv=None):
    ap = argparse.ArgumentParser(description="生成 #PES0090 自造折线几何")
    ap.add_argument("--template",
                    default=str(Path(__file__).with_name("StemAndCandlewick_Sample.pes")),
                    help="模板 .pes（需含 CEmbLine 元素；默认同目录 StemAndCandlewick_Sample.pes）")
    ap.add_argument("--attr-from", default=None, help="取 0x142 属性头的 .pes（缺省=模板）")
    ap.add_argument("--out", required=True)
    ap.add_argument("--points", action="append", default=[],
                    help="一条折线的 mm 点列: \"x,y;x,y;...\"，可重复")
    ap.add_argument("--shape", default=None, choices=("rect", "star", "zigzag", "curve"))
    ap.add_argument("--size", default="40x25", help="shape 的宽高 mm，如 40x25")
    ap.add_argument("--n", type=int, default=200, help="curve/zigzag 点数")
    ap.add_argument("--pos", action="append", default=[],
                    help="对象中心目标 mm: \"x,y\"，可重复（与折线一一对应）")
    ap.add_argument("--spec", default=None, help="JSON: [{points:[[x,y]...], pos:[x,y]}]（mm）")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)

    raw = []
    if a.spec:
        spec = json.loads(Path(a.spec).read_text())
        for item in spec:
            raw.append(([(float(x), float(y)) for x, y in item["points"]],
                        tuple(float(v) for v in item.get("pos", [0, 0]))))
    if a.points or a.shape:
        groups = [parse_points(s) for s in a.points]
        if a.shape:
            w, h = [float(v) for v in a.size.lower().split("x")]
            groups.append(shape_points(a.shape, (w, h), a.n))
        poss = [tuple(float(v) for v in s.split(",")) for s in a.pos]
        if not poss:
            poss = [(0.0, 0.0)] * len(groups)
        elif len(poss) == 1 and len(groups) > 1:
            poss = poss * len(groups)
        if len(poss) != len(groups):
            raise SystemExit("--pos 数 %d 与折线数 %d 不一致" % (len(poss), len(groups)))
        for pts, pos in zip(groups, poss):
            raw.append((pts, pos))
    if not raw:
        raise SystemExit("至少给一组 --points 或 --shape")

    lines = [center_to(pts, pos) for pts, pos in raw]
    blob, pec_off, delta = build(a.template, lines, a.out, a.attr_from)
    ns = [len(p) for p in lines]
    if not a.quiet:
        print("模板      : %s" % a.template)
        print("输出      : %s  (%d B, PEC=0x%X)" % (a.out, len(blob), pec_off))
        print("对象数 N  : %d   点数 %s" % (len(lines), ns))
        print("对象表    : %d 行 = 12*%d = %d B" % (len(lines) * 3, len(lines), 36 * len(lines)))
        for i, pts in enumerate(lines):
            xs = [x for x, y in pts]; ys = [y for x, y in pts]
            print("  e%d  n=%3d  bbox(0.1mm) x %d..%d  y %d..%d"
                  % (i, len(pts), min(xs), max(xs), min(ys), max(ys)))
    ok, rep = selfcheck(a.out, ns, delta)
    if not a.quiet:
        print("自检:")
        for r in rep:
            print(r)
    print("SELFCHECK %s" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
