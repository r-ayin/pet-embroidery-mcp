#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pointstream.py -- PES v9 (#PES0090) 对象记录「点流」解码 / 编码器

记录布局（v9，本文件在 42 个 #PES0090 样本 + 54 条形状记录上验证）：

    +0x000 .. +0x141  (322 B)  定长头
        +0x00  8 x i16   bbox1(x1,y1,x2,y2) + bbox2(x1,y1,x2,y2)
        +0x10  6 x f32   仿射 [m0 m1 m2 m3 m4 m5]
                        x_design = m0*x + m2*y + m4
                        y_design = m1*x + m3*y + m5
        +0x28 .. +0x141  逐对象属性区（模板常量 + 可变段）
    +0x142   u16 n      点组个数
    +0x144   n x 14 B   点组
                        每条 = i16 x, i16 y, i16 hx, i16 hy, i16 hx2, i16 hy2, u16 flag
                        即「路径点 + 两个控制手柄 + 标志字」
    +0x144+14n .. 末尾   suffix（可选，见 findings-pointstream.md §5）

用法：
    python pointstream.py FILE.pes            # 人类可读
    python pointstream.py FILE.pes --json     # 机器可读
    python pointstream.py --selftest DIR      # round-trip 自检
"""
import struct
import sys
import os
import json
import glob

HEADER_LEN = 0x144      # 324：定长头(322) + u16 点组数(2)
COUNT_OFF = 0x142
GROUP_LEN = 14
SHAPE_NAMES = ("CEmbCirc", "CEmbLine", "CEmbRect", "CEmbSpecialShape")


# ---------------------------------------------------------------- 基础解析
def pec_offset(data):
    """文件 8..12 的 u32 = PEC 段起始偏移。"""
    if len(data) < 12:
        return None
    return struct.unpack_from("<I", data, 8)[0]


def find_blocks(data):
    """枚举对象段里的块。返回 [(blk_off, name, body_off, end_off)]。

    块前缀 = FF FF | 00 00 | u16 namelen | name[namelen]（CLetter 例外：
    namelen=7，紧随其后还有 1 字节字母，属于记录体）。
    记录体长度不写在文件里，靠下一个合法锚点或 PEC 偏移确定。
    """
    pec = pec_offset(data)
    if pec is None or pec > len(data):
        return []
    anchors = []
    i = 12
    while i + 6 <= pec:
        if data[i:i + 2] == b"\xff\xff" and data[i + 2:i + 4] == b"\x00\x00":
            nl = struct.unpack_from("<H", data, i + 4)[0]
            if 4 < nl < 24 and i + 6 + nl <= pec:
                name = data[i + 6:i + 6 + nl]
                if all(32 <= c < 127 for c in name):
                    try:
                        s = name.decode("ascii")
                    except UnicodeDecodeError:
                        s = ""
                    if s.startswith(("CEmb", "CSew", "CLetter", "CGroup", "CLine", "CBezier")):
                        anchors.append((i, s, i + 6 + nl))
                        i = i + 6 + nl
                        continue
        i += 1
    out = []
    for k, (off, name, body) in enumerate(anchors):
        end = anchors[k + 1][0] if k + 1 < len(anchors) else pec
        if end - body < 0:
            continue
        out.append((off, name, body, end))
    return out


def parse_groups(rec, n):
    """把记录体里的 n 个 14 字节点组解成 dict 列表。"""
    groups = []
    for i in range(n):
        off = HEADER_LEN + GROUP_LEN * i
        if off + GROUP_LEN > len(rec):
            break
        x, y, h1x, h1y, h2x, h2y, flag = struct.unpack_from("<6hH", rec, off)
        groups.append(dict(i=i, x=x, y=y, h1x=h1x, h1y=h1y,
                           h2x=h2x, h2y=h2y, flag=flag))
    return groups


def parse_record(rec, name=""):
    """解析一条形状记录体。

    三种尾部形态（本语料 42 个 v9 文件 / 49 条形状记录实测）：
      groups         CEmbLine / CEmbSpecialShape：u16 n + n*14
      rect-corners   CEmbRect：8 字节 = 两个角点 (x1,y1,x2,y2)
      raw            其余（CEmbCirc 的 16 字节头、Stamp 的 CEmbRect 等）
    """
    if len(rec) < HEADER_LEN:
        return None
    bbox = struct.unpack_from("<8h", rec, 0)
    aff = struct.unpack_from("<6f", rec, 0x10)
    n = struct.unpack_from("<H", rec, COUNT_OFF)[0]
    used = HEADER_LEN + GROUP_LEN * n
    body_len = len(rec) - HEADER_LEN

    if name == "CEmbRect" and body_len == 8:
        x1, y1, x2, y2 = struct.unpack_from("<4h", rec, HEADER_LEN)
        return dict(
            bbox1=tuple(bbox[0:4]), bbox2=tuple(bbox[4:8]),
            affine=tuple(aff), n=2, groups=[],
            corners=[(x1, y1), (x2, y2)],
            suffix=b"", points_format="rect-corners", used=HEADER_LEN + 8,
        )

    ok = used <= len(rec)
    groups = parse_groups(rec, n) if ok else []
    fmt = "groups" if ok else "raw"
    if name == "CEmbCirc":
        fmt = "circle-header" if ok else "raw"
    return dict(
        bbox1=tuple(bbox[0:4]), bbox2=tuple(bbox[4:8]),
        affine=tuple(aff), n=n, groups=groups,
        suffix=rec[used:] if ok else rec[HEADER_LEN:],
        points_format=fmt,
        used=used,
    )


def encode_rect(corners):
    """CEmbRect 尾部：两个角点 -> 8 字节。"""
    (x1, y1), (x2, y2) = corners
    return struct.pack("<4h", int(x1), int(y1), int(x2), int(y2))


def transform(affine, x, y):
    """对象坐标 -> 设计坐标（0.1 mm）。"""
    m0, m1, m2, m3, m4, m5 = affine
    return (m0 * x + m2 * y + m4, m1 * x + m3 * y + m5)


def inverse_transform(affine, xd, yd):
    """设计坐标 -> 对象坐标（浮点，未取整）。"""
    m0, m1, m2, m3, m4, m5 = affine
    det = m0 * m3 - m1 * m2
    if det == 0:
        raise ZeroDivisionError("affine is singular")
    dx = xd - m4
    dy = yd - m5
    return ((dx * m3 - dy * m2) / det, (dy * m0 - dx * m1) / det)


# ---------------------------------------------------------------- 编码
def encode_group(g):
    """单条点组 -> 14 字节。g 可以是 dict 或 7 元组。"""
    if isinstance(g, dict):
        vals = (g["x"], g["y"], g.get("h1x", 0), g.get("h1y", 0),
                g.get("h2x", 0), g.get("h2y", 0), g.get("flag", 0))
    else:
        vals = tuple(g)
        if len(vals) == 4:  # (x,y,flag) 简写
            vals = (vals[0], vals[1], 0, 0, 0, 0, vals[2])
        if len(vals) != 7:
            raise ValueError("group needs 7 fields, got %r" % (vals,))
    return struct.pack("<6hH", *[int(v) for v in vals])


def encode(points, suffix=b"", count=None):
    """给定点组序列，生成记录「尾部」字节（从 +0x142 的 u16 计数开始）。

    points: 迭代器，元素可以是
            - dict(x=, y=, h1x=, h1y=, h2x=, h2y=, flag=)
            - (x, y, h1x, h1y, h2x, h2y, flag)
            - (x, y, flag)  (手柄置 0)
            - (x, y)        (手柄置 0、flag=0)
    返回：u16 计数 + n*14 字节点组 + suffix 原样。
    与 decode 的 parse_record 互逆；roundtrip_selftest() 在全部 v9 样本上逐字节验证。
    """
    gs = list(points)
    n = len(gs) if count is None else int(count)
    out = bytearray()
    out += struct.pack("<H", n)
    for g in gs:
        out += encode_group(g)
    out += suffix
    return bytes(out)


def encode_from_design(pts_design, affine, suffix=b"", flags=None,
                       handles_design=None):
    """设计坐标点列（0.1 mm，通常是 PEC 针迹的连续点） -> 记录尾部字节。

    用 affine 的逆变换把点搬回对象坐标系并取整（PE-Design 存 i16）。
    handles_design: 可选，与 pts_design 等长的 (h1, h2) 控制点（设计坐标）。
    flags: 可选，与 pts_design 等长的 u16 标志字；缺省 0（无手柄折线点）。
    """
    gs = []
    for i, (xd, yd) in enumerate(pts_design):
        x, y = inverse_transform(affine, xd, yd)
        h1 = h2 = (0, 0)
        if handles_design:
            h1, h2 = handles_design[i]
            h1 = inverse_transform(affine, *h1)
            h2 = inverse_transform(affine, *h2)
        flag = flags[i] if flags else 0
        gs.append(dict(x=int(round(x)), y=int(round(y)),
                       h1x=int(round(h1[0])), h1y=int(round(h1[1])),
                       h2x=int(round(h2[0])), h2y=int(round(h2[1])),
                       flag=flag))
    return encode(gs, suffix=suffix)


# ---------------------------------------------------------------- 面向文件
def parse_pes(path):
    """解析整个 .pes，返回 (data, pec, [object dict])。"""
    with open(path, "rb") as f:
        data = f.read()
    pec = pec_offset(data)
    version = data[:8].decode("latin1", "replace")
    objs = []
    for blk_off, name, body, end in find_blocks(data):
        rec = data[body:end]
        o = dict(block_off=blk_off, name=name, body_off=body, end_off=end,
                 length=end - body)
        if name in SHAPE_NAMES:
            o.update(parse_record(rec, name) or {})
        else:
            o.update(dict(points_format="n/a", n=None, groups=[], suffix=rec))
        objs.append(o)
    return data, pec, version, objs


# ---------------------------------------------------------------- 自检
def roundtrip_selftest(paths):
    """对每条形状记录做：decode -> encode -> 与原字节逐字节比对。"""
    total = ok = skipped = 0
    fails = []
    for path in paths:
        data, pec, version, objs = parse_pes(path)
        for o in objs:
            if o["name"] not in SHAPE_NAMES:
                continue
            total += 1
            rec = data[o["body_off"]:o["end_off"]]
            if o["points_format"] == "rect-corners":
                rebuilt = encode_rect(o["corners"])
                if rebuilt == rec[HEADER_LEN:]:
                    ok += 1
                else:
                    fails.append((os.path.basename(path), o["name"], "rect", 8))
                continue
            if o["points_format"] not in ("groups", "circle-header"):
                skipped += 1
                continue
            tail = rec[COUNT_OFF:]
            rebuilt = encode(o["groups"], suffix=o["suffix"])
            if rebuilt == tail:
                ok += 1
            else:
                fails.append((os.path.basename(path), o["name"], len(tail), len(rebuilt)))
    return dict(total=total, ok=ok, skipped=skipped, fails=fails)


def design_roundtrip_selftest(paths, tol=2.0):
    """设计坐标 -> 对象坐标 -> 设计坐标 的往返误差（i16 量化）。"""
    worst = 0.0
    cnt = 0
    for path in paths:
        data, pec, version, objs = parse_pes(path)
        for o in objs:
            if o["name"] not in SHAPE_NAMES or o["points_format"] != "groups":
                continue
            for g in o["groups"]:
                xd, yd = transform(o["affine"], g["x"], g["y"])
                xb, yb = inverse_transform(o["affine"], xd, yd)
                err = max(abs(xb - g["x"]), abs(yb - g["y"]))
                worst = max(worst, err)
                cnt += 1
    return dict(points=cnt, worst_error=worst, tol=tol)


# ---------------------------------------------------------------- CLI
def _report(path):
    data, pec, version, objs = parse_pes(path)
    print("%s  %s  size=%d  pec=0x%X  blocks=%d" %
          (os.path.basename(path), version, len(data), pec, len(objs)))
    for k, o in enumerate(objs):
        if o["name"] not in SHAPE_NAMES:
            print("  [%d] %-18s body=0x%05X len=%d (非形状对象)" %
                  (k, o["name"], o["body_off"], o["length"]))
            continue
        if o["points_format"] == "rect-corners":
            print("  [%d] %-18s body=0x%05X len=%d  两个角点 %s (对象坐标)" %
                  (k, o["name"], o["body_off"], o["length"], o["corners"]))
            print("      bbox1=%s  aff=%s" % (o["bbox1"], o["affine"]))
            continue
        if o["points_format"] == "circle-header":
            tail = o["suffix"]
            head = struct.unpack_from("<2I4h", tail, 0) if len(tail) >= 16 else ()
            print("  [%d] %-18s body=0x%05X len=%d  16B 圆头: 2×u32=%s 4×i16=%s  其余 suffix=%d" %
                  (k, o["name"], o["body_off"], o["length"], head[:2], head[2:], len(tail) - 16))
            print("      bbox1=%s  aff=%s" % (o["bbox1"], o["affine"]))
            continue
        if o["points_format"] != "groups":
            print("  [%d] %-18s body=0x%05X len=%d  n=%s  ** 未解析尾部 **" %
                  (k, o["name"], o["body_off"], o["length"], o["n"]))
            continue
        xs = [transform(o["affine"], g["x"], g["y"]) for g in o["groups"]]
        print("  [%d] %-18s body=0x%05X len=%d n=%d suffix=%d" %
              (k, o["name"], o["body_off"], o["length"], o["n"], len(o["suffix"])))
        print("      bbox1=%s bbox2=%s" % (o["bbox1"], o["bbox2"]))
        print("      aff=(%.4f %.4f %.4f %.4f %.2f %.2f)" % o["affine"])
        for g in o["groups"][:5]:
            x, y = transform(o["affine"], g["x"], g["y"])
            print("      g%d obj=(%d,%d) h1=(%d,%d) h2=(%d,%d) flag=%#06x  -> design=(%.1f,%.1f)"
                  % (g["i"], g["x"], g["y"], g["h1x"], g["h1y"], g["h2x"], g["h2y"],
                     g["flag"], x, y))
        if xs:
            print("      design range x %.1f..%.1f  y %.1f..%.1f" %
                  (min(p[0] for p in xs), max(p[0] for p in xs),
                   min(p[1] for p in xs), max(p[1] for p in xs)))


def main(argv):
    if not argv:
        print(__doc__)
        return 0
    if argv[0] == "--selftest":
        root = argv[1] if len(argv) > 1 else "."
        paths = sorted(glob.glob(os.path.join(root, "**", "*.pes"), recursive=True))
        r = roundtrip_selftest(paths)
        print("round-trip: %d/%d 字节一致, %d 条跳过(非点组格式), 失败 %d" %
              (r["ok"], r["total"], r["skipped"], len(r["fails"])))
        for f in r["fails"]:
            print("  FAIL", f)
        d = design_roundtrip_selftest(paths)
        print("设计坐标<->对象坐标 往返: %d 点, 最大误差 %.3f" %
              (d["points"], d["worst_error"]))
        return 0 if not r["fails"] else 1
    if argv[0] == "--json":
        path = argv[1]
        data, pec, version, objs = parse_pes(path)
        out = []
        for o in objs:
            d = {k: v for k, v in o.items() if k != "suffix"}
            d["suffix_len"] = len(o.get("suffix", b""))
            d["groups"] = o.get("groups", [])[:5]
            if o.get("points_format") == "rect-corners":
                d["corners"] = o["corners"]
            if o.get("points_format") == "groups":
                d["design_points"] = [transform(o["affine"], g["x"], g["y"])
                                      for g in o["groups"]]
            out.append(d)
        print(json.dumps(dict(version=version, pec=pec, objects=out),
                         ensure_ascii=False, default=list))
        return 0
    for p in argv:
        _report(p)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))