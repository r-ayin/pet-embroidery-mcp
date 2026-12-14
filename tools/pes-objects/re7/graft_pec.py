#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""graft_pec.py -- #PES0090 (PES v9) 容器 PEC 段移植器（v1.0）

把「设计 .pes」里我们引擎产出的 PEC 段整体移植进 PE-DESIGN v9 对象容器，
替换容器里的模板占位 PEC，并同步所有相关字段。

被同步的字段::

  +0x008  u32       PEC 偏移                 <- 重新计算
  +0x024  15 x u16  固定区2 #1/#2            <- 绣框 W/H（mm），可选 --hoop
  线程表  u16 count + 记录                   <- 必须 == PEC palette 数量，不一致按源设计重建
  PEC+0x03  16 B    设计名                   <- 可选 --pec-name（缺省取输出文件名）
  PEC+0x30  u8      color_changes             <- 来自源 PEC（整段移植，不用重算）
  PEC+0x31  n B     PEC 调色板                <- 同上
  PEC+0x202 3 x u8  stitch block 长度         <- 同上
  PEC+0x208/0x20A   设计宽/高（0.1mm）        <- 机器读到的设计尺寸，来自源 PEC
  PEC 图形块 (1+cc+1) x 228 B                <- 同上
  PEC 尾块（PEC graphics palette）           <- 默认整段照搬源文件（--tail）

用法::

  python3 graft_pec.py --src design.pes --container runs_full.pes --out out.pes
  python3 graft_pec.py ... --pec-name KISSV6 --hoop 130x180 --svg design.svg --verify

自检（退出码 0 = 全绿）::

  S1 文件结构（magic / PEC 偏移 / EOF）
  S2 对象段（count / 元素体长 / 残块 16+24N / 对象表 / 拼回逐字节一致）
  S3 PEC 窗口逐字节（除 --pec-name 改写的 16 B）+ 尾块
  S4 PEC 头字段（cc / palette / block_len / 宽高 / 0xFF 结束 / 图形块数）
  S5 线程表 vs palette（数量 + RGB 一致）
  S6 pyembroidery 逐针比对（--verify）
"""
import argparse
import gzip
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from v9layout import (  # noqa: E402
    cstr,
    locate_thread_table,
    thread_record,
)

V9_MAGIC = b"#PES0090"
PEC_HEADER = 512
THUMB = 228            # 48x38 单色位图 = 6 B x 38 行
HYBRID_MAGIC = b"ZZSVG001"
HYBRID_FOOTER = 16

HEADER_LEN = 0x142
COUNT_OFF = 0x142
GROUP_LEN = 14


def u16(d, o):
    return struct.unpack_from("<H", d, o)[0]


def u32(d, o):
    return struct.unpack_from("<I", d, o)[0]


def s8(d, o):
    n = d[o]
    return bytes(d[o + 1:o + 1 + n]), o + 1 + n


# ------------------------------------------------------------------ PES v9 头
def parse_v9_header(d):
    if bytes(d[:8]) != V9_MAGIC:
        raise SystemExit("容器不是 #PES0090：%r" % bytes(d[:8]))
    h = dict(magic=bytes(d[:8]), pec=u32(d, 8))
    p = 12
    h["flag"] = u16(d, p); p += 2
    h["ascii"] = bytes(d[p:p + 2]); p += 2
    md = []
    for _name in ("name", "category", "author", "keywords", "comments"):
        s, p = s8(d, p); md.append(s)
    h["metadata"] = md
    h["hoop7_off"] = p
    h["hoop7"] = [u16(d, p + 2 * i) for i in range(7)]; p += 14
    h["hoop_name_off"] = p
    h["hoop_name"], p = s8(d, p)
    h["fixed2_off"] = p
    h["fixed2"] = [u16(d, p + 2 * i) for i in range(15)]; p += 30
    h["image_off"] = p
    h["image"], p = s8(d, p)
    h["bg_off"] = p
    h["bg"] = struct.unpack_from("<6f", d, p); p += 24
    h["pages_off"] = p
    h["pages"] = [u16(d, p + 2 * i) for i in range(5)]; p += 10
    h["counts_off"] = p
    h["fills"], h["motifs"], h["feather"], h["thread_count"] = [u16(d, p + 2 * i) for i in range(4)]
    p += 8
    h["thread_table_off"] = p
    recs = []
    for _ in range(h["thread_count"]):
        st = p
        cat, p = s8(d, p)
        rgb = bytes(d[p:p + 3]); p += 3
        pad = d[p]; p += 1
        kind = u32(d, p); p += 4
        no, p = s8(d, p)
        brand, p = s8(d, p)
        tail, p = s8(d, p)
        recs.append(dict(start=st, end=p, catalog=cat, rgb=rgb, pad=pad, kind=kind,
                         no=no, brand=brand, tail=tail))
    h["threads"] = recs
    h["header_end"] = p
    h["obj_count"] = u16(d, p)
    return h


def make_thread_record(catalog, rgb_hex, name):
    cat = catalog.encode("ascii")
    nm = name.encode("latin-1")
    rgb = bytes.fromhex(rgb_hex)
    return (bytes([len(cat)]) + cat + rgb + b"\x00" + b"\x0a\x00\x00\x00"
            + bytes([len(nm)]) + nm + bytes([10]) + b"EMBROIDERY" + b"\x00")

# ------------------------------------------------------------------ 线程表定位
# 线程表定位与记录解析已抽到 ../v9layout.py（两种头部排布通用）
_cstr = cstr
_thread_record = thread_record


# ------------------------------------------------------------------ PEC
def pec_end_marker(d, off, core):
    """扫描 stitch 流里的 0xFF 结束标记。"""
    i = off + PEC_HEADER + 0x10
    stop = off + core
    while i < stop:
        b = d[i]
        if b == 0xFF:
            return True, i
        if b == 0xFE and i + 1 < stop and d[i + 1] == 0xB0:
            i += 3
            continue
        i += 2 if b & 0x80 else 1
        if i >= stop:
            break
        b2 = d[i]
        i += 2 if b2 & 0x80 else 1
    return False, i


def parse_pec(d, off):
    # 512 B PEC 头 + 16 B stitch block 头（0x200..0x20F）都要读到
    if off + 0x210 > len(d):
        raise SystemExit("PEC @0x%X 越界（文件 %d B）" % (off, len(d)))
    if bytes(d[off:off + 3]) != b"LA:":
        raise SystemExit("PEC @0x%X 签名不是 LA:（%r）" % (off, bytes(d[off:off + 3])))
    q = d[off:off + 0x210]
    cc = q[0x30]
    blen = q[0x202] | (q[0x203] << 8) | (q[0x204] << 16)
    core = PEC_HEADER + blen + (cc + 2) * THUMB
    span = min(core, len(d) - off)
    has_end, end_at = pec_end_marker(d, off, span)
    return dict(off=off, name=bytes(q[3:19]), stride=q[0x22], icon_h=q[0x23],
                cc=cc, colors=bytes(q[0x31:0x31 + cc + 1]), block_len=blen,
                width=u16(q, 0x208), height=u16(q, 0x20A),
                has_end=has_end, end_at=end_at, core=core,
                n_colors=cc + 1)


def source_pec_section(path):
    """返回 (原始字节, PEC 偏移, PEC 信息, PEC 段字节, 尾块长度, 说明)。"""
    d = Path(path).read_bytes()
    if len(d) < 16:
        raise SystemExit("源文件太小")
    pec = u32(d, 8)
    if not (12 <= pec < len(d)):
        raise SystemExit("源 PEC 偏移非法 0x%X" % pec)
    info = parse_pec(d, pec)
    core_end = pec + info["core"]
    tail_end = None
    note = ""
    if len(d) >= HYBRID_FOOTER and bytes(d[-8:]) == HYBRID_MAGIC:
        plen = u32(d, len(d) - HYBRID_FOOTER)
        payload_start = len(d) - HYBRID_FOOTER - plen
        if payload_start >= core_end:
            tail_end = payload_start
            note = "hybrid footer（payload %d B）" % plen
    if tail_end is None:
        rest = len(d) - core_end
        if 0 <= rest <= 65536:
            tail_end = len(d)
            note = "PEC 是最后一段，余下 %d B 全算尾块" % rest
        else:
            tail_end = core_end
            note = "尾部 %d B 过大，按无尾块处理" % rest
    return d, pec, info, bytes(d[pec:tail_end]), tail_end - core_end, note


# ------------------------------------------------------------------ 对象段
def _csewseg_len(d, off, limit):
    """CSewSeg 体长：A,B,n0 + n0 点 + 若干 0x80xx 段 + 尾表。"""
    A, B, n0 = struct.unpack_from("<3H", d, off)
    p = off + 6 + 4 * n0
    guard = 0
    while p + 8 <= limit and guard < 1000000:
        tag = u16(d, p)
        if tag == 0xFFFF or (tag & 0xFF00) != 0x8000:
            break
        count = u16(d, p + 6)
        p += 8 + 4 * count
        guard += 1
    if p + 2 > limit:
        raise SystemExit("CSewSeg 越界 @0x%X" % off)
    nt = u16(d, p)
    p += 2 + 4 * nt
    return p - off


def _body_len(cls, d, off, limit):
    if cls == "CEmbOne":
        return 60          # 40 B 公共头 + 20 B 扩展（findings-text-figseg §2）
    if cls == "CSewSeg":
        return _csewseg_len(d, off, limit)
    if off + HEADER_LEN + 2 > limit:
        raise SystemExit("元素体越界 @0x%X" % off)
    n = u16(d, off + COUNT_OFF)
    if cls in ("CEmbLine", "CEmbSpecialShape", "CEmbBezier"):
        return HEADER_LEN + 2 + GROUP_LEN * n
    if cls == "CEmbCirc":
        return HEADER_LEN + 18
    if cls == "CEmbRect":
        return HEADER_LEN + 8
    raise SystemExit("未校准的类 %s @0x%X" % (cls, off))


def parse_objects(d, pec):
    mark = b"\xff\xff\x00\x00"
    first = None
    i = 12
    while True:
        j = d.find(mark, i, pec)
        if j < 0:
            break
        nl = u16(d, j + 4)
        name = bytes(d[j + 6:j + 6 + nl])
        if 3 <= nl <= 24 and all(32 <= c < 127 for c in name):
            first = j
            break
        i = j + 2
    if first is None:
        raise SystemExit("找不到对象段起始（无新类标记）")
    count = u16(d, first - 2)
    table_start = pec - 12 * count
    if table_start <= first:
        raise SystemExit("count=%d 与对象表位置矛盾" % count)
    names = []
    elems = []
    pos = first
    k = -1
    while pos < table_start:
        tag = u16(d, pos)
        if not (tag == 0xFFFF or (tag & 0x8000)):
            break                      # 块链结束，后面是 16 B 0 + 表格区
        k += 1
        if tag == 0xFFFF:
            nl = u16(d, pos + 4)
            cls = bytes(d[pos + 6:pos + 6 + nl]).decode("ascii")
            if cls not in names:
                names.append(cls)
            body_off = pos + 6 + nl
            kind = "new"
        elif tag & 0x8000:
            idx = tag & 0x7FFF
            if not (1 <= idx <= len(names)):
                raise SystemExit("元素 %d 类引用越界" % k)
            cls = names[idx - 1]
            body_off = pos + 2
            kind = "ref"
        else:
            raise SystemExit("元素 %d 非法 tag 0x%04X @0x%X" % (k, tag, pos))
        blen = _body_len(cls, d, body_off, table_start)
        end = body_off + blen
        if end > table_start:
            raise SystemExit("块 %d (%s) 越界" % (k, cls))
        elems.append(dict(index=k, tag_off=pos, tag=tag, kind=kind, cls=cls,
                          body_off=body_off, body_len=blen, end=end,
                          bbox1=struct.unpack_from("<4h", d, body_off),
                          aff=struct.unpack_from("<6f", d, body_off + 0x10),
                          color_id=u16(d, body_off + 0x2E) if blen >= 0x30 else None,
                          fill_color_id=u16(d, body_off + 0x96) if blen >= 0x98 else None))
        pos = end
    rows = [struct.unpack_from("<III", d, table_start + 12 * t) for t in range(count)]
    return dict(count=count, elems=elems, table_start=table_start,
                residual=(pos, table_start), tail_end=pos, rows=rows,
                classes=names, header=bytes(d[:first - 2]))


def build_cemb_one(bbox, width, height):
    """v9 原生 CEmbOne 记录（60 B = 40 B 公共头 + 20 B 扩展）。

    扩展 = (u16 1, u16 origin_x, u16 origin_y, u16 width, u16 height,
            4 x u16 0, u16 segcount+1)。实测自 Angel/ChristmasTree/Horse/Frame。
    """
    x0, y0, x1, y1 = bbox
    body = bytearray()
    body += struct.pack("<8h", x0, y0, x1, y1, x0, y0, x1, y1)
    body += struct.pack("<6f", 1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    body += struct.pack("<10H", 1, 0, 0, width & 0xFFFF, height & 0xFFFF,
                        0, 0, 0, 0, 1)
    return struct.pack("<HHH", 0xFFFF, 0, 7) + b"CEmbOne" + bytes(body)


def build_csewseg_empty():
    """v9 原生 CSewSeg 记录（0 段）：u16 A=0, u16 B=0, u16 n0=0, u16 nt=0。"""
    return (struct.pack("<HHH", 0xFFFF, 0, 7) + b"CSewSeg"
            + struct.pack("<3H", 0, 0, 0) + struct.pack("<H", 0))


def insert_stitch_container(work, cobjs):
    """在首个 CEmbLine 前插入 CEmbOne + CSewSeg 两条容器记录。

    容器不产生对象（官方 v9 样本 20/42 有这对记录），因此对象 count / 对象表不变；
    但类注册表多出 2 项，原本 0x8001 引用的 CEmbLine 变成 0x8003。
    """
    if not cobjs["elems"]:
        return work, 0
    ins_off = cobjs["elems"][0]["tag_off"]
    x0, y0, x1, y1 = objects_bbox(cobjs)
    ins = build_cemb_one((x0, y0, x1, y1), x1 - x0, y1 - y0) + build_csewseg_empty()
    out = bytearray(work[:ins_off]) + ins + bytearray(work[ins_off:])
    for e in cobjs["elems"][1:]:
        struct.pack_into("<H", out, e["tag_off"] + len(ins), 0x8003)
    return out, len(ins)


CONTAINERS = ("CEmbOne", "CSewSeg", "CSewFigSeg")


def object_elems(objs):
    return [e for e in objs["elems"] if e["cls"] not in CONTAINERS]


def objects_bbox(objs):
    es = object_elems(objs)
    xs0 = [e["bbox1"][0] for e in es]
    ys0 = [e["bbox1"][1] for e in es]
    xs1 = [e["bbox1"][2] for e in es]
    ys1 = [e["bbox1"][3] for e in es]
    return min(xs0), min(ys0), max(xs1), max(ys1)


def _nearest_rgb_index(rgb, palette):
    """Find exact RGB match in palette (list of 0xRRGGBB ints), else nearest Euclidean."""
    try:
        return palette.index(rgb)
    except ValueError:
        r0, g0, b0 = (rgb >> 16) & 0xFF, (rgb >> 8) & 0xFF, rgb & 0xFF
        best_i, best_d = 0, 1 << 30
        for i, p in enumerate(palette):
            dr = r0 - ((p >> 16) & 0xFF)
            dg = g0 - ((p >> 8) & 0xFF)
            db = b0 - (p & 0xFF)
            d = dr * dr + dg * dg + db * db
            if d < best_d:
                best_i, best_d = i, d
        return best_i


# ------------------------------------------------------------------ 移植
def graft(src, container, out, pec_name=None, hoop=None, tail_mode="source",
          svg=None, verify=False, stitch_block=False):
    sd, spec, sinfo, pec_section, src_tail_len, src_note = source_pec_section(src)
    cd = Path(container).read_bytes()
    ch = parse_v9_header(cd)
    cinfo = parse_pec(cd, ch["pec"])
    cobjs = parse_objects(cd, ch["pec"])
    ncolors = sinfo["n_colors"]
    log = []

    # ---- 0) 可选：插入 CEmbOne + CSewSeg 容器记录（0 段，不产生对象）
    ins = b""
    ins_off_in_prefix = None
    if stitch_block:
        ins = (build_cemb_one(objects_bbox(cobjs),
                              objects_bbox(cobjs)[2] - objects_bbox(cobjs)[0],
                              objects_bbox(cobjs)[3] - objects_bbox(cobjs)[1])
               + build_csewseg_empty())
        log.append("插入 CEmbOne + CSewSeg 容器记录 +%d B（0 段，对象数不变）" % len(ins))

    src_threads = None
    try:
        import pyembroidery as pe
        p = pe.read(src)
        src_threads = [int(t.color) & 0xFFFFFF for t in p.threadlist]
    except Exception as exc:
        log.append("WARN pyembroidery 读源线程表失败：%s" % exc)

    # ---- 1) 线程表：必须 == PEC palette 且 RGB == 源设计
    #
    # 定位：v9 头有两种排布（官方样本 / PE-DESIGN tutorial 克隆），线程表的绝对
    # 偏移不同，但都满足「表尾 == 对象数 u16」（= 首元素 tag_off - 2）。按这个
    # 不变式定位，不要用 parse_v9_header 的固定字段顺序猜：克隆排布会把 0 当成
    # thread_count、把 header_end 算到 metadata 之后，于是把 header 之后的全部
    # 字节（含容器自己的 PEC 段）都当成「表外数据」搬进 prefix。
    stop = cobjs["elems"][0]["tag_off"] - 2 if cobjs["elems"] else ch["header_end"]
    tt = locate_thread_table(cd, stop)
    if tt:
        tt_count, tt_recs = tt["count"], tt["recs"]
        cut_count, cut_tail = tt["count_off"], tt["end"]
        log.append("线程表定位：%d 条 @0x%X..0x%X（表尾 == 对象数 u16 @0x%X）"
                   % (tt_count, cut_count, cut_tail, stop))
    else:
        tt_count, tt_recs = ch["thread_count"], ch["threads"]
        cut_count, cut_tail = ch["counts_off"] + 6, ch["header_end"]
        log.append("WARN 线程表未按「表尾 == 对象数 u16」定位到，退回 parse_v9_header "
                   "字段（count=%d，表 @0x%X..0x%X）" % (tt_count, cut_count, cut_tail))

    prefix = bytearray(cd[:ch["pec"]])
    old_rgbs = [int.from_bytes(r["rgb"], "big") for r in tt_recs]
    expected_obj_rgbs = []
    expected_fill_rgbs = []
    for e in object_elems(cobjs):
        cid = e["color_id"]
        expected_obj_rgbs.append(old_rgbs[cid] if (cid is not None and 0 <= cid < len(old_rgbs)) else None)
        fcid = e.get("fill_color_id")
        expected_fill_rgbs.append(old_rgbs[fcid] if (fcid is not None and 0 <= fcid < len(old_rgbs)) else None)

    need_rgb_fix = False
    if src_threads and len(src_threads) >= ncolors:
        for i in range(ncolors):
            if i >= tt_count:
                need_rgb_fix = True
            elif int.from_bytes(tt_recs[i]["rgb"], "big") != src_threads[i]:
                need_rgb_fix = True
    if tt_count != ncolors or need_rgb_fix:
        if not src_threads or len(src_threads) < ncolors:
            raise SystemExit("线程表要重建，但拿不到源设计 %d 条线程 RGB" % ncolors)
        new_rgbs = src_threads[:ncolors]
        recs = [make_thread_record("%03d" % (800 + i), "%06X" % new_rgbs[i], "C%d" % (i + 1))
                for i in range(ncolors)]
        blob = b"".join(recs)
        # 只重写 [count 字段, 表尾) 这一段，后面接 cd[表尾:PEC]（对象数 + 对象段 +
        # 残块 + 对象表）。绝不能用 cd[表尾:]：那会把容器自己的 PEC 段整段搬进
        # prefix，输出变成「旧 PEC 留在对象段之后 + 新 PEC 接在文件末尾」。
        prefix = (bytearray(cd[:cut_count]) + struct.pack("<H", ncolors) + blob
                  + bytearray(cd[cut_tail:ch["pec"]]))
        header_delta = len(prefix) - ch["pec"]
        remapped = 0
        for e, want_rgb, want_fill_rgb in zip(object_elems(cobjs), expected_obj_rgbs, expected_fill_rgbs):
            changed = False
            if want_rgb is not None and e["body_len"] >= 0x30:
                new_cid = _nearest_rgb_index(want_rgb, new_rgbs)
                if new_cid != e["color_id"]:
                    struct.pack_into("<H", prefix, e["body_off"] + header_delta + 0x2E, new_cid)
                    changed = True
            if want_fill_rgb is not None and e["body_len"] >= 0x98:
                new_fcid = _nearest_rgb_index(want_fill_rgb, new_rgbs)
                if new_fcid != e.get("fill_color_id"):
                    struct.pack_into("<H", prefix, e["body_off"] + header_delta + 0x96, new_fcid)
                    changed = True
            if changed:
                remapped += 1
        log.append("线程表重建：%d -> %d 条（prefix %+d B，对象色号重映射 %d/%d）"
                   % (tt_count, ncolors, header_delta, remapped, len(expected_obj_rgbs)))
    else:
        log.append("线程表：%d 条 == PEC palette %d，RGB 与源一致，无需重建"
                   % (tt_count, ncolors))

    # ---- 2) 固定区2 #1/#2（绣框 W/H, mm）
    if hoop is not None and ch["fixed2_off"] + 6 <= cut_count:
        struct.pack_into("<HH", prefix, ch["fixed2_off"] + 2, hoop[0], hoop[1])
        log.append("固定区2 #1/#2（绣框）= %d x %d mm" % hoop)

    # ---- 2.5) 插入容器记录（在首个对象之前；类注册表多 2 项，引用 0x8001 -> 0x8003）
    if ins:
        delta = len(prefix) - ch["pec"]
        ins_off = cobjs["elems"][0]["tag_off"] + delta
        prefix = bytearray(prefix[:ins_off]) + ins + bytearray(prefix[ins_off:])
        for e in cobjs["elems"][1:]:
            struct.pack_into("<H", prefix, e["tag_off"] + delta + len(ins), 0x8003)

    # ---- 3) 拼 PEC 段
    core = pec_section[:sinfo["core"]]
    if tail_mode == "source":
        tail_bytes = pec_section[sinfo["core"]:]
    elif tail_mode == "template":
        tail_bytes = bytes(cd[ch["pec"] + cinfo["core"]:])
    else:
        tail_bytes = b""
    pec_off = len(prefix)
    new = bytearray(prefix)
    new += core
    new += tail_bytes
    struct.pack_into("<I", new, 8, pec_off)

    # ---- 4) PEC 设计名
    name_written = None
    if pec_name:
        nm = pec_name.encode("ascii")[:8].ljust(16)
        new[pec_off + 3:pec_off + 19] = nm
        name_written = nm

    # ---- 5) 可选 hybrid SVG payload（trailer 模式）
    payload_len = 0
    if svg:
        svg_bytes = Path(svg).read_bytes()
        payload = gzip.compress(svg_bytes, compresslevel=6, mtime=0)
        new += payload
        new += struct.pack("<II", len(payload), zlib.crc32(payload) & 0xFFFFFFFF) + HYBRID_MAGIC
        payload_len = len(payload)
        log.append("hybrid payload：%d B gzip + 16 B footer（trailer）" % payload_len)

    Path(out).write_bytes(bytes(new))

    # ================================================================ 自检
    nd = Path(out).read_bytes()
    checks = []

    def chk(ok, label, detail=""):
        checks.append((bool(ok), label, detail))
        return bool(ok)

    npec = u32(nd, 8)
    chk(bytes(nd[:8]) == V9_MAGIC and npec == pec_off, "S1 magic + PEC 偏移",
        "PEC=0x%X（文件 %d B）" % (npec, len(nd)))
    nheader = parse_v9_header(nd)
    nobjs = parse_objects(nd, npec)
    nstop = nobjs["elems"][0]["tag_off"] - 2 if nobjs["elems"] else nheader["header_end"]
    ntt = locate_thread_table(nd, nstop)
    ntt_count = ntt["count"] if ntt else nheader["thread_count"]
    ntt_recs = ntt["recs"] if ntt else nheader["threads"]
    chk(ntt_count == ncolors, "S5 线程表条数 == palette",
        "%d vs %d（表 @0x%X，表尾 0x%X）" % (ntt_count, ncolors,
                                            ntt["count_off"] if ntt else -1, nstop))
    rgb_ok = True
    if src_threads:
        for i in range(min(ncolors, len(ntt_recs))):
            if int.from_bytes(ntt_recs[i]["rgb"], "big") != src_threads[i]:
                rgb_ok = False
    chk(rgb_ok, "S5 线程 RGB == 源设计", ",".join(t["rgb"].hex().upper() for t in ntt_recs))
    new_rgb_set = {int.from_bytes(r["rgb"], "big") for r in ntt_recs}
    obj_rgb_bad = 0
    for e, want_rgb, want_fill_rgb in zip(object_elems(nobjs), expected_obj_rgbs, expected_fill_rgbs):
        if want_rgb is not None and e["color_id"] is not None:
            if not (0 <= e["color_id"] < len(ntt_recs)):
                obj_rgb_bad += 1
            elif int.from_bytes(ntt_recs[e["color_id"]]["rgb"], "big") != want_rgb and want_rgb in new_rgb_set:
                obj_rgb_bad += 1
        if want_fill_rgb is not None and e.get("fill_color_id") is not None:
            if not (0 <= e["fill_color_id"] < len(ntt_recs)):
                obj_rgb_bad += 1
            elif int.from_bytes(ntt_recs[e["fill_color_id"]]["rgb"], "big") != want_fill_rgb and want_fill_rgb in new_rgb_set:
                obj_rgb_bad += 1
    chk(obj_rgb_bad == 0, "S5 对象色号 +0x2E/+0x96 颜色一致",
        "不匹配 %d / %d" % (obj_rgb_bad, len(expected_obj_rgbs)))
    a_end, b_end = nobjs["residual"]
    n_obj_blocks = len(object_elems(nobjs))
    chk(n_obj_blocks == nobjs["count"] == cobjs["count"], "S2 对象数",
        "%d 个对象 / %d 个块（容器 %d）" % (n_obj_blocks, len(nobjs["elems"]),
                                          len(nobjs["elems"]) - n_obj_blocks))
    tail_span = npec - nobjs["tail_end"]
    chk(tail_span == 16 + 36 * nobjs["count"], "S2 尾区 == 16+36N", "%d B" % tail_span)
    chk(nobjs["table_start"] == npec - 12 * nobjs["count"], "S2 对象表 == PEC-12N",
        "0x%X" % nobjs["table_start"])
    # 生成器的「表格区」= 16 B 0 + 3 行/对象，从末元素之后一直排到 PEC-12N；
    # split_elements 把前 16+24N 叫残块、最后 12N 叫对象表，这里按整段核对。
    ok_rows = True
    rb = nobjs["tail_end"] + 16
    for i in range(nobjs["count"]):
        for k, item in enumerate((0, 2, 1)):
            if struct.unpack_from("<III", nd, rb + 12 * (3 * i + k)) != (i, item, 1):
                ok_rows = False
    chk(ok_rows, "S2 表格区 == N*3 行 (id,0/2/1,1)", "%d 行" % (3 * nobjs["count"]))
    rebuilt = bytearray()
    rebuilt += nobjs["header"]
    rebuilt += struct.pack("<H", nobjs["count"])
    for e in nobjs["elems"]:
        rebuilt += nd[e["tag_off"]:e["end"]]
    rebuilt += nd[a_end:b_end]
    rebuilt += nd[nobjs["table_start"]:npec]
    rebuilt += nd[npec:]
    chk(bytes(rebuilt) == nd, "S2 拼回逐字节一致", "%d B" % len(rebuilt))
    ninfo = parse_pec(nd, npec)
    chk(ninfo["cc"] == sinfo["cc"] and ninfo["colors"] == sinfo["colors"], "S4 PEC cc + palette",
        "cc=%d palette=%s" % (ninfo["cc"], ninfo["colors"].hex().upper()))
    chk(ninfo["block_len"] == sinfo["block_len"] and ninfo["width"] == sinfo["width"]
        and ninfo["height"] == sinfo["height"], "S4 block_len / 宽高",
        "%d B, %.1f x %.1f mm" % (ninfo["block_len"], ninfo["width"] / 10.0, ninfo["height"] / 10.0))
    chk(ninfo["has_end"], "S4 stitch 流 0xFF 结束标记", "@0x%X" % ninfo["end_at"])
    expect = bytearray(core)
    if name_written:
        expect[3:19] = name_written
    chk(bytes(nd[npec:npec + len(core)]) == bytes(expect), "S3 PEC 核心逐字节",
        "%d B（name 字段%s）" % (len(core), "已改写" if name_written else "原样"))
    chk(bytes(nd[npec + len(core):npec + len(core) + len(tail_bytes)]) == bytes(tail_bytes),
        "S3 PEC 尾块 == %s" % tail_mode, "%d B（源：%s）" % (len(tail_bytes), src_note))
    chk(len(pec_section) - sinfo["core"] == src_tail_len, "S3 源尾块长度自洽",
        "%d B" % src_tail_len)

    stitch_report = None
    if verify:
        try:
            import pyembroidery as pe
            pa = pe.read(src)
            pb = pe.read(out)
            A = [(int(x), int(y), int(c)) for x, y, c in pa.stitches]
            B = [(int(x), int(y), int(c)) for x, y, c in pb.stitches]
            same_len = len(A) == len(B)
            n = min(len(A), len(B))
            maxdx = maxdy = bad = 0
            first_bad = None
            for i in range(n):
                dx = abs(A[i][0] - B[i][0]); dy = abs(A[i][1] - B[i][1])
                maxdx = max(maxdx, dx); maxdy = max(maxdy, dy)
                if A[i] != B[i]:
                    bad += 1
                    if first_bad is None:
                        first_bad = (i, A[i], B[i])
            stitch_report = dict(src_events=len(A), out_events=len(B), same_len=same_len,
                                 compared=n, max_dx=maxdx, max_dy=maxdy, mismatch=bad,
                                 first_bad=first_bad,
                                 src_threads=["%06X" % (int(t.color) & 0xFFFFFF) for t in pa.threadlist],
                                 out_threads=["%06X" % (int(t.color) & 0xFFFFFF) for t in pb.threadlist])
            chk(same_len and bad == 0, "S6 逐针序列 == 源设计",
                "%d 事件，max|dx|=%d max|dy|=%d，不一致 %d" % (len(A), maxdx, maxdy, bad))
        except Exception as exc:
            chk(False, "S6 pyembroidery 逐针比对", "异常：%s" % exc)

    return dict(src=src, container=container, out=out, pec_off=pec_off,
                pec_core=len(core), pec_tail=len(tail_bytes), payload_len=payload_len,
                n_colors=ncolors, cc=sinfo["cc"], palette=sinfo["colors"].hex().upper(),
                width=sinfo["width"], height=sinfo["height"], block_len=sinfo["block_len"],
                obj_count=nobjs["count"], obj_bbox=objects_bbox(nobjs),
                hoop=tuple(nheader["fixed2"][1:3]), fixed2=nheader["fixed2"],
                hoop7=nheader["hoop7"], hoop_name=nheader["hoop_name"].decode("latin-1"),
                threads=["%s" % t["rgb"].hex().upper() for t in ntt_recs],
                pec_name=bytes(nd[pec_off + 3:pec_off + 19]).decode("latin-1"),
                checks=checks, stitch=stitch_report, log=log, file_size=len(nd),
                src_note=src_note)


def main(argv=None):
    ap = argparse.ArgumentParser(description="#PES0090 容器 PEC 段移植（带自检）")
    ap.add_argument("--src", required=True, help="设计 .pes（PEC 来源）")
    ap.add_argument("--container", required=True, help="#PES0090 容器 .pes（对象段 + 模板占位 PEC）")
    ap.add_argument("--out", required=True, help="输出 .pes")
    ap.add_argument("--pec-name", default=None, help="PEC 设计名（<=8 ASCII；缺省取输出文件名）")
    ap.add_argument("--hoop", default=None, help="绣框 WxH（mm），如 130x180；缺省保留容器值")
    ap.add_argument("--tail", dest="tail_mode", default="source",
                    choices=("source", "template", "none"), help="PEC 尾块来源（缺省 source）")
    ap.add_argument("--svg", default=None, help="可选：把 SVG 作为 hybrid payload 追加（trailer）")
    ap.add_argument("--verify", action="store_true", help="pyembroidery 逐针比对")
    ap.add_argument("--stitch-block", dest="stitch_block", action="store_true",
                    help="插入 CEmbOne + CSewSeg 容器记录（0 段；满足 Rust audit gate1 的 "
                         "CEmbOne/CSewSeg 检查，不产生对象）")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    a = ap.parse_args(argv)

    hoop = None
    if a.hoop:
        try:
            w, h = a.hoop.lower().split("x")
            hoop = (int(w), int(h))
        except Exception:
            raise SystemExit("--hoop 格式应为 WxH（mm），如 130x180")

    pec_name = a.pec_name
    if pec_name is None:
        stem = Path(a.out).stem.upper()
        pec_name = "".join(c for c in stem if 32 <= ord(c) < 127)
        if not pec_name:
            pec_name = None

    rep = graft(a.src, a.container, a.out, pec_name=pec_name, hoop=hoop,
                tail_mode=a.tail_mode, svg=a.svg, verify=a.verify,
                stitch_block=a.stitch_block)

    if a.json:
        import json
        print(json.dumps(rep, ensure_ascii=False, indent=2, default=str))
        return 0

    print("源设计  : %s" % rep["src"])
    print("容器    : %s" % rep["container"])
    print("输出    : %s  (%d B)" % (rep["out"], rep["file_size"]))
    print("")
    print("  PEC 偏移      : 0x%X" % rep["pec_off"])
    print("  PEC 段        : header 512 + block %d + 图形 %d x 228 + 尾块 %d = %d B"
          % (rep["block_len"], rep["cc"] + 2, rep["pec_tail"], rep["pec_core"] + rep["pec_tail"]))
    print("  色块/palette  : %d 色（cc=%d，palette=%s）" % (rep["n_colors"], rep["cc"], rep["palette"]))
    print("  PEC 设计尺寸  : %.1f x %.1f mm（0x208/0x20A = %d x %d）"
          % (rep["width"] / 10.0, rep["height"] / 10.0, rep["width"], rep["height"]))
    print("  对象段        : count=%d，几何 bbox=%d..%d x %d..%d（%.1f x %.1f mm）"
          % (rep["obj_count"], rep["obj_bbox"][0], rep["obj_bbox"][2], rep["obj_bbox"][1],
             rep["obj_bbox"][3], (rep["obj_bbox"][2] - rep["obj_bbox"][0]) / 10.0,
             (rep["obj_bbox"][3] - rep["obj_bbox"][1]) / 10.0))
    print("  线框（固定区2 #1/#2）: %d x %d mm；固定区1=%s"
          % (rep["hoop"][0], rep["hoop"][1], rep["hoop7"]))
    print("  线程表        : %s" % ",".join(rep["threads"]))
    print("  PEC 名        : %r" % rep["pec_name"])
    if rep["payload_len"]:
        print("  hybrid payload: %d B" % rep["payload_len"])
    print("")
    for line in rep["log"]:
        print("  . " + line)
    print("")
    print("自检:")
    ok = True
    for good, label, detail in rep["checks"]:
        ok = ok and good
        print("  [%s] %-30s %s" % ("OK" if good else "FAIL", label, detail))
    if rep["stitch"]:
        st = rep["stitch"]
        print("")
        print("  逐针: 源 %d 事件 / 新 %d 事件（同长=%s），比对 %d，max|dx|=%d max|dy|=%d，不一致 %d"
              % (st["src_events"], st["out_events"], st["same_len"], st["compared"],
                 st["max_dx"], st["max_dy"], st["mismatch"]))
        if st["first_bad"]:
            print("  第一处差异: #%d 源 %s vs 新 %s" % st["first_bad"])
    print("")
    print("SELFCHECK %s" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
