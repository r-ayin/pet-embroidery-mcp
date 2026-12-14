#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_tatami.py -- 单字段 Probe 生成器（PES v9 对象段）

一次只改一个字段，其余字节原样保留，并强制做三件自洽性校验：
  count 不变 / 元素数不变 / 每个元素体长不变 / 文件长度不变。
任何一项不满足即拒绝产出（打印第一处差异）。

用法::

  # 单一 probe：elem 0 的 +0x064 由 45 改为 25
  python probe_tatami.py --src A.pes --dst B.pes --elem 0 --off 0x064 --value 25

  # 多字段（第二件事的对照实验）：可重复 --patch off=value
  python probe_tatami.py --src A.pes --dst B.pes --elem 0 --patch 0x064=25 --patch 0x074=1

  # 对全部同族元素打同一字段
  python probe_tatami.py --src A.pes --dst B.pes --all --off 0x064 --value 25

输出：逐字节 diff 清单（偏移 / 原值 / 新值 / 宽度），以及自洽性校验结果。
"""
from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path

MARK = b"\xff\xff\x00\x00"
HEADER_LEN = 0x142
GROUP_LEN = 14


def u16(buf, off):
    return struct.unpack_from("<H", buf, off)[0]


def find_section(data):
    """返回 (对象段起始标记偏移, PEC 偏移)；对象段前 2 字节是 count。"""
    if not data.startswith(b"#PES"):
        raise SystemExit("不是 PES 文件")
    pec = struct.unpack_from("<I", data, 8)[0]
    if not (12 <= pec <= len(data)):
        raise SystemExit("PEC 偏移非法: 0x%X" % pec)
    i = 12
    while True:
        j = data.find(MARK, i, pec)
        if j < 0:
            return None, pec
        nl = u16(data, j + 4)
        name = data[j + 6:j + 6 + nl]
        if 3 <= nl <= 24 and all(32 <= c < 127 for c in name):
            return j, pec
        i = j + 2


def body_len(cls, buf, off, limit):
    """已知类的体长（与 split_elements.py 同一套公式；本脚本只用于定基线）。"""
    n = u16(buf, off + HEADER_LEN)
    if cls in ("CEmbLine", "CEmbSpecialShape", "CEmbBezier"):
        return HEADER_LEN + 2 + GROUP_LEN * n
    if cls == "CEmbCirc":
        return HEADER_LEN + 18
    if cls == "CEmbRect":
        return HEADER_LEN + 8
    return None


def walk(data, first, pec):
    """顺序解析元素，返回 [(index, cls, tag_off, body_off, body_len)]。"""
    count = u16(data, first - 2)
    table_start = pec - 12 * count
    names, elems = [], []
    pos = first
    for k in range(count):
        tag = u16(data, pos)
        if tag == 0xFFFF:
            nl = u16(data, pos + 4)
            cls = data[pos + 6:pos + 6 + nl].decode("ascii")
            body_off = pos + 6 + nl
            if cls not in names:
                names.append(cls)
        elif tag & 0x8000:
            idx = tag & 0x7FFF
            cls = names[idx - 1]
            body_off = pos + 2
        else:
            raise SystemExit("元素 %d 非法 tag 0x%04X @0x%X" % (k, tag, pos))
        blen = body_len(cls, data, body_off, table_start)
        if blen is None:
            raise SystemExit("元素 %d (%s) 未知类，无法定长" % (k, cls))
        elems.append((k, cls, pos, body_off, blen))
        pos = body_off + blen
    return count, table_start, names, elems, pos


WIDTHS = {"u8": 1, "u16": 2, "i16": 2, "u32": 4}


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--dst", required=True)
    ap.add_argument("--elem", type=int, default=0)
    ap.add_argument("--all", action="store_true", help="作用于全部同类元素")
    ap.add_argument("--off", default=None, help="体偏移，如 0x064")
    ap.add_argument("--value", type=int, default=None)
    ap.add_argument("--width", default="u16", choices=list(WIDTHS))
    ap.add_argument("--patch", action="append", default=[], help="off=value 形式，可重复")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    patches = []
    if args.off is not None:
        patches.append((int(args.off, 0), args.value))
    for expr in args.patch:
        o, v = expr.split("=")
        patches.append((int(o, 0), int(v, 0)))
    if not patches:
        ap.error("至少给一个 --off/--value 或 --patch")

    src = Path(args.src)
    data = bytearray(src.read_bytes())
    first, pec = find_section(data)
    if first is None:
        raise SystemExit("找不到对象段")
    count, table_start, names, elems, tail = walk(bytes(data), first, pec)

    targets = elems if args.all else [e for e in elems if e[0] == args.elem]
    if not targets:
        raise SystemExit("元素 %d 不存在（共 %d 个）" % (args.elem, len(elems)))

    w = WIDTHS[args.width]
    apply_list = []
    for (k, cls, tag_off, body_off, blen) in targets:
        for (off, val) in patches:
            if off + w > blen:
                raise SystemExit("元素 %d (%s): 偏移 0x%X+%d 超出体长 %d"
                                 % (k, cls, off, w, blen))
            pos = body_off + off
            old = bytes(data[pos:pos + w])
            fmt = {"u8": "<B", "u16": "<H", "i16": "<h", "u32": "<I"}[args.width]
            struct.pack_into(fmt, data, pos, val & ((1 << (8 * w)) - 1) if args.width != "i16" else val)
            new = bytes(data[pos:pos + w])
            apply_list.append((k, cls, pos, off, old, new))

    # ---- 三件套自洽性校验（基于改后字节重新解析）----
    after = bytes(data)
    first2, pec2 = find_section(after)
    ok = True
    msgs = []
    if len(after) != len(src.read_bytes()):
        ok = False; msgs.append("文件长度变了")
    if first2 != first:
        ok = False; msgs.append("对象段起点变了 0x%X -> 0x%X" % (first, first2))
    if pec2 != pec:
        ok = False; msgs.append("PEC 偏移变了 0x%X -> 0x%X" % (pec, pec2))
    try:
        count2, table2, names2, elems2, tail2 = walk(after, first2, pec2)
    except SystemExit as e:
        ok = False; msgs.append("改后无法解析: %s" % e)
        count2 = table2 = tail2 = None
    if ok:
        if count2 != count:
            ok = False; msgs.append("count %d -> %d" % (count, count2))
        if len(elems2) != len(elems):
            ok = False; msgs.append("元素数 %d -> %d" % (len(elems), len(elems2)))
        for a, b in zip(elems, elems2):
            if a[4] != b[4]:
                ok = False; msgs.append("元素 %d 体长 %d -> %d" % (a[0], a[4], b[4]))
                break
        if table2 != table_start:
            ok = False; msgs.append("对象表位移 0x%X -> 0x%X" % (table_start, table2))

    print("文件 %s (%d B)  count=%d  元素=%d  对象表=0x%X  PEC=0x%X"
          % (src.name, len(data), count, len(elems), table_start, pec))
    print("元素: " + ", ".join("%d:%s@0x%X(len=%d)" % (e[0], e[1], e[3], e[4]) for e in elems))
    print()
    print("逐字节 diff（共 %d 处写入）:" % len(apply_list))
    for (k, cls, pos, off, old, new) in apply_list:
        print("  文件偏移 0x%06X  elem %d (%s) 体+0x%03X   %s -> %s   [%s]"
              % (pos, k, cls, off, old.hex(" "), new.hex(" "),
                 ("宽度%d %s" % (w, args.width))))
    print()
    print("自洽性: %s" % ("通过 (count/元素数/体长/表位移/文件长度 全部不变)" if ok
                        else "失败 -> " + "; ".join(msgs)))
    if not ok:
        print("拒绝产出（未写文件）")
        return 3
    if not args.dry_run:
        Path(args.dst).write_bytes(bytes(data))
        print("已写出: %s" % args.dst)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
