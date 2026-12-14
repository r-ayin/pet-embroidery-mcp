#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""split_elements.py -- 按「公式」把 #PES0090 (PES v9) 的对象段切成元素。

对象段布局（实测）::

    [PES 头 ...][u16 count][count 个元素][残块 post-block][对象表 12*count][PEC ...]

元素 = 2 字节 class tag + 体
    tag == 0xFFFF : 新类 -> 后跟 u16 schema(=0)、u16 namelen、类名(namelen 字节)
    tag == 0x8000|k : 引用第 k 个「已见过的新类」(1 基)

体长不写在文件里，必须按类的公式算出来（不能在体里搜 0xFFFF/0x8001 切元素，
因为体里会出现伪 tag）。本脚本内置实测校准过的公式表，见 BODY_LEN。

用法::

    python split_elements.py FILE.pes [FILE2.pes ...]        # 人类可读
    python split_elements.py FILE.pes --json                 # 机器可读
    python split_elements.py FILE.pes --verify               # 追加自检（拼回比对）
"""
import json
import struct
import sys
from pathlib import Path

MARK = b"\xff\xff\x00\x00"

# 每条形状记录共用的定长头：
#   +0x00  8 x i16   两个 RECT（bbox1 / bbox2）
#   +0x10  6 x f32   仿射 m0..m5， x_design = m0*x + m2*y + m4
#   +0x28 .. +0x141  逐对象属性区
#   +0x142 u16 n     点组个数
#   +0x144 n x 14    点组
HEADER_LEN = 0x142
COUNT_OFF = 0x142
GROUP_LEN = 14


def _u16(buf, off):
    return struct.unpack_from("<H", buf, off)[0]


# ---------------------------------------------------------------- 体长公式
def body_len(cls, buf, off, limit):
    """按类公式算元素体长。buf=整文件, off=体起始, limit=对象表起点(上界).

    返回 (长度, 说明) 或 (None, 原因)。
    """
    if off + HEADER_LEN + 2 > limit:
        return None, "体越界(0x%X)" % off
    n = _u16(buf, off + COUNT_OFF)

    if cls == "CEmbCirc":
        # 圆没有点组：0x142 定长头 + 18 字节私有尾
        #   (u16 == 0, u32, u32, 4 x i16 矩形)
        # 主体实测 = 340（MotifOffset / ShapeTool / FloralLine1 / FloralLine2）；
        # 另有 342 的变体（LineSew / RegionSew / PipingStitch），多出的 2 字节
        # 落在 0x28..0x142 的属性区，见 findings-split.md §6。
        return HEADER_LEN + 18, "定长 0x142 + 18B 尾"
    if cls == "CEmbRect":
        # 无点组，尾部就是 2 个角点 (4 x i16)
        return HEADER_LEN + 8, "2 角点 (4xi16)"
    if cls in ("CEmbLine", "CEmbSpecialShape", "CEmbBezier"):
        return HEADER_LEN + 2 + GROUP_LEN * n, "u16n=%d 点组" % n
    return None, "未校准的类 %s" % cls


# ---------------------------------------------------------------- 解析
def parse(path):
    data = Path(path).read_bytes()
    if len(data) < 12:
        raise ValueError("文件太短")
    pec = struct.unpack_from("<I", data, 8)[0]
    if not (12 <= pec <= len(data)):
        raise ValueError("PEC 偏移非法: 0x%X" % pec)

    # 1. 对象段起点 = 第一个「新类」标记；count 在其前 2 字节
    first = None
    i = 12
    while True:
        j = data.find(MARK, i, pec)
        if j < 0:
            break
        nl = _u16(data, j + 4)
        name = data[j + 6:j + 6 + nl]
        if 3 <= nl <= 24 and all(32 <= c < 127 for c in name):
            first = j
            break
        i = j + 2
    if first is None:
        raise ValueError("找不到对象段起始（无新类标记）")
    if first < 2:
        raise ValueError("对象段起始异常: 0x%X" % first)

    count = _u16(data, first - 2)
    table_start = pec - 12 * count
    if table_start <= first:
        raise ValueError("count=%d 与对象表位置矛盾 (table_start=0x%X < first=0x%X)"
                         % (count, table_start, first))

    # 2. 顺序走元素
    names = []
    elems = []
    pos = first
    for k in range(count):
        tag = _u16(data, pos)
        if tag == 0xFFFF:
            schema = _u16(data, pos + 2)
            nl = _u16(data, pos + 4)
            name = data[pos + 6:pos + 6 + nl]
            if not (3 <= nl <= 24 and all(32 <= c < 127 for c in name)):
                raise ValueError("元素 %d: 非法类名 @0x%X" % (k, pos))
            cls = name.decode("ascii")
            schema_val = schema
            body_off = pos + 6 + nl
            if cls not in names:
                names.append(cls)
            kind = "new"
        elif tag & 0x8000:
            idx = tag & 0x7FFF
            if not (1 <= idx <= len(names)):
                raise ValueError("元素 %d: 类引用 %d 越界(已见 %d 类) @0x%X"
                                 % (k, idx, len(names), pos))
            cls = names[idx - 1]
            schema_val = None
            body_off = pos + 2
            kind = "ref"
        else:
            raise ValueError("元素 %d: 非法 tag 0x%04X @0x%X" % (k, tag, pos))

        blen, note = body_len(cls, data, body_off, table_start)
        if blen is None:
            raise ValueError("元素 %d (%s) @0x%X: %s" % (k, cls, pos, note))
        end = body_off + blen
        if end > table_start:
            raise ValueError("元素 %d (%s) 越界: end=0x%X > table=0x%X"
                             % (k, cls, end, table_start))
        elems.append(dict(index=k, tag_off=pos, tag=tag, kind=kind, schema=schema_val,
                          cls=cls, body_off=body_off, body_len=blen, end=end,
                          note=note, n_points=_u16(data, body_off + COUNT_OFF)
                          if blen >= HEADER_LEN + 2 else None))
        pos = end

    # 3. 对象表
    rows = [struct.unpack_from("<III", data, table_start + 12 * t) for t in range(count)]

    return dict(path=str(path), data=data, pec=pec, count=count, table_start=table_start,
                section_start=first - 2, elems=elems, tail_end=pos,
                residual=(pos, table_start), rows=rows, classes=names,
                header=data[:first - 2])


def reassemble(p):
    """按解析结果把文件逐字节拼回去，返回 (新建字节, 是否完全一致)。"""
    d = p["data"]
    out = bytearray()
    out += p["header"]                       # PES 头（到 count 之前）
    out += struct.pack("<H", p["count"])     # count
    for e in p["elems"]:
        out += d[e["tag_off"]:e["end"]]      # tag + 体，原字节
    a, b = p["residual"]
    out += d[a:b]                            # 残块
    out += d[p["table_start"]:p["pec"]]      # 对象表
    out += d[p["pec"]:]                      # PEC 及之后
    return bytes(out), bytes(out) == d


def fmt_report(p):
    d = p["data"]
    lines = []
    lines.append("文件 %s  大小 %d  PEC=0x%X" % (Path(p["path"]).name, len(d), p["pec"]))
    lines.append("对象段: count 在 0x%X (值 %d)，首个元素 0x%X，对象表 0x%X..0x%X"
                 % (p["section_start"], p["count"], p["elems"][0]["tag_off"],
                    p["table_start"], p["pec"]))
    lines.append("已见类表: %s" % ", ".join("%d=%s" % (i + 1, c) for i, c in enumerate(p["classes"])))
    lines.append("")
    lines.append("  #  tag       类型  类名                 体起点     体长   元素起止")
    lines.append("  -  --------- ----  -------------------  ---------  -----  --------------------")
    for e in p["elems"]:
        lines.append("  %d  0x%04X   %-4s %-19s  0x%06X  %5d  0x%06X..0x%06X (%d B)"
                     % (e["index"], e["tag"], e["kind"], e["cls"], e["body_off"],
                        e["body_len"], e["tag_off"], e["end"], e["end"] - e["tag_off"]))
    a, b = p["residual"]
    lines.append("")
    lines.append("元素结束于 0x%X；残块 0x%X..0x%X (%d B)；对象表 0x%X (%d 行 x 12 B)"
                 % (p["tail_end"], a, b, b - a, p["table_start"], p["count"]))
    for t, r in enumerate(p["rows"]):
        lines.append("    表[%d] object_id=%d item_id=%d %d" % (t, r[0], r[1], r[2]))
    return "\n".join(lines)


def verify(path):
    p = parse(path)
    ok_count = len(p["elems"]) == p["count"]
    a, b = p["residual"]
    ok_end = p["tail_end"] + (b - a) == p["table_start"]
    blob, same = reassemble(p)
    return dict(path=Path(path).name,
                count_header=p["count"], elements_split=len(p["elems"]), count_ok=ok_count,
                elem_end=p["tail_end"], table_start=p["table_start"],
                residual=b - a, span_ok=ok_end,
                reassembled_bytes=len(blob), file_bytes=len(p["data"]),
                byte_identical=same)


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    as_json = "--json" in argv
    do_verify = "--verify" in argv
    files = [a for a in argv if not a.startswith("--")]
    rc = 0
    for f in files:
        try:
            p = parse(f)
        except Exception as exc:
            print("!! %s: %s" % (f, exc))
            rc = 1
            continue
        if as_json:
            out = {k: v for k, v in p.items() if k not in ("data", "header")}
            print(json.dumps(out, ensure_ascii=False, indent=2))
        else:
            print(fmt_report(p))
        if do_verify:
            v = verify(f)
            print()
            print("自检: count=%d 切出=%d -> %s | 元素末=0x%X 残块=%d 表起=0x%X -> %s | "
                  "拼回 %d B 逐字节一致=%s"
                  % (v["count_header"], v["elements_split"],
                     "OK" if v["count_ok"] else "FAIL",
                     v["elem_end"], v["residual"], v["table_start"],
                     "OK" if v["span_ok"] else "FAIL",
                     v["reassembled_bytes"], v["byte_identical"]))
            if not (v["count_ok"] and v["span_ok"] and v["byte_identical"]):
                rc = 1
        print()
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
