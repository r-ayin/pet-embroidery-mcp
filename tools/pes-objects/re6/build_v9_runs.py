#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_v9_runs.py -- #PES0090 (PES v9) 生成器 v2：**每个 run 一个 CEmbLine 对象**。

与 re4/build_v9.py 的差别
----------------------
    旧版（v9）：每个色块压成 1 条折线 -> 1 个元素。块内多个 run（trim/jump 分隔）
                被直线连起来，画面上出现原设计里没有的「假线」。
    新版（本文件）：色块内按 trim/jump 切成 run，**每个 run 一个 CEmbLine 元素**，
                不再跨 run 连线；对象数 N = run 总数。长 run 可用 --max-points
                折半拆成多个元素（每个元素仍是连续折线）。

对象段公式（与 re3/re4 完全一致，未改动）::

    [模板头 0 .. count_off)][u16 N][N 个 CEmbLine][残块 16+24N][对象表 12N][模板 PEC]

    元素 = tag + 体；体 = 0x142 定长头 + u16 n + n*14 点组
    tag  : 首个对象 0xFFFF + u16 0 + u16 len + "CEmbLine"；其余 0x8001（引用第 1 个类）
    +0x00  8 x i16  bbox1(仿射后设计坐标) / bbox2(四周 +margin)
    +0x10  6 x f32  仿射 m0..m5 = (1,0,0,1, ox, oy)，点列写局部坐标
    +0x2E  u16      线色号 = 线程表下标（0 基）
    +0x12E/+0x13A u16 = n - delta（delta 从模板反推，本模板 = 2；写错会 CRT 崩溃）
    +0x142 u16 n

线程表（PES 头，止于 count 之前）重建为「每个色块一条」，name 用非色号串 "C<i>"
强制走 RGB 通道（见 re5/findings-color.md）。元素 +0x2E = 该 run 所属色块下标。

用法::

    python build_v9_runs.py --in design.pes --out out.pes \
        --budget 0 --max-points 200 --palette-from-design
    python build_v9_runs.py --in design.pes --out out.pes --budget 2400 \
        --colors "#EFE3B9,#B27624,#000000,#2A1301,#4F5556,#D0A660,#C0392B,#1F7A1F"

    --budget 0      = 全量保留源点（最高保真，缺省）
    --max-points M  = 单元素点数上限，超长 run 折半拆分（缺省 200）
"""
import argparse
import struct
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "re2"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "re3"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "re4"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "re5"))

import design_lib as dl
import split_elements as se
import build_shape_pes as bsp
import color_map as cm

TEMPLATE = os.environ.get("V9_TEMPLATE", "StemAndCandlewick_Sample.pes")
HEADER_LEN = 0x142
COUNT_OFF = 0x142
GROUP_LEN = 14
NEW_TAG = 0xFFFF
REF_TAG = 0x8001
CLS = "CEmbLine"
ATTR_CNT_OFF1 = 0x12E
ATTR_CNT_OFF2 = 0x13A
COLOR_OFF = 0x2E

# 模板内容区（design 坐标 0.1mm）：x 583..1421, y 527..1436
TEMPLATE_BOX = (583, 527, 1421, 1436)

# 单个元素的最少点数：0x12E/0x13A 写 n-delta，n 太小时派生字段会算出 0/负数
# （PE-DESIGN 有崩溃风险），故给一个下限。
MIN_PTS = 6


# ---------------------------------------------------------------- 模板
def target_offset(design_box, target_box=TEMPLATE_BOX):
    """把 design_box 中心对到 target_box 中心，返回整数平移 (tx, ty)。"""
    dx0, dy0, dx1, dy1 = design_box
    tx0, ty0, tx1, ty1 = target_box
    return (int(round((tx0 + tx1) / 2.0 - (dx0 + dx1) / 2.0)),
            int(round((ty0 + ty1) / 2.0 - (dy0 + dy1) / 2.0)))


def load_template_meta(path):
    """返回 dict(header, attr, pec, delta, threads)。

    header = 模板 0..count_off（含线程表）；attr = 模板第一条 CEmbLine 的 0x142 头；
    pec = 模板 PEC 段；delta = 反推的派生计数字段偏移量（n - 0x12E 值）。
    """
    p = se.parse(path)
    d = p["data"]
    attr = None
    delta = None
    for e in p["elems"]:
        if e["cls"] != CLS:
            continue
        attr = bytes(d[e["body_off"]:e["body_off"] + HEADER_LEN])
        n = struct.unpack_from("<H", d, e["body_off"] + COUNT_OFF)[0]
        v = struct.unpack_from("<H", attr, ATTR_CNT_OFF1)[0]
        if 0 <= n - v <= 8:
            delta = n - v
        break
    if attr is None:
        raise SystemExit("模板 %s 里没有 %s 元素" % (path, CLS))
    if delta is None:
        delta = 2
    header = bytes(p["header"])
    t = cm.parse_thread_table(d)
    if t["end"] != len(header):
        raise SystemExit("线程表止于 0x%X，与对象数起点 0x%X 不一致" % (t["end"], len(header)))
    return dict(header=header, attr=attr, pec=bytes(d[p["pec"]:]), delta=delta,
                threads=t, count_off=len(header))


def rebake_header(meta, colors):
    """把模板头里的线程表重建成 len(colors) 条（RGB 精确生效），返回新 header。"""
    header = meta["header"]
    t = meta["threads"]
    recs = [cm.make_record("%03d" % (800 + i), colors[i].lstrip("#").upper(),
                           "C%d" % (i + 1)) for i in range(len(colors))]
    blob = b"".join(recs)
    if t["end"] != len(header):
        raise SystemExit("模板线程表位置异常")
    return header[:t["count_off"]] + struct.pack("<H", len(colors)) + blob


# ---------------------------------------------------------------- 元素
def build_element(first, attr, pts, delta, color_id, off, margin=8, place="affine"):
    if first:
        head = struct.pack("<HHH", NEW_TAG, 0, len(CLS)) + CLS.encode("ascii")
    else:
        head = struct.pack("<H", REF_TAG)
    body = bytearray(attr)
    ox, oy = off if place == "affine" else (0, 0)
    xs = [x + ox for x, y in pts]
    ys = [y + oy for x, y in pts]
    x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
    struct.pack_into("<8h", body, 0, x0, y0, x1, y1,
                     x0 - margin, y0 - margin, x1 + margin, y1 + margin)
    struct.pack_into("<6f", body, 0x10, 1.0, 0.0, 0.0, 1.0, float(ox), float(oy))
    struct.pack_into("<H", body, COLOR_OFF, color_id)
    n = len(pts)
    struct.pack_into("<H", body, ATTR_CNT_OFF1, (n - delta) & 0xFFFF)
    struct.pack_into("<H", body, ATTR_CNT_OFF2, (n - delta) & 0xFFFF)
    body += struct.pack("<H", n)
    for x, y in pts:
        body += struct.pack("<6hH", x, y, 0, 0, 0, 0, 0)
    return head + bytes(body)


def build_tail(nobj):
    """残块 16 字节 0x00 + 每对象 3 行 (u32 id, u32 item, u32 1)，item 依次 0,2,1。

    其中前 16+24N 字节被 split_elements 归入「残块」，最后 12N 字节是对象表。
    """
    out = bytearray(16)
    for i in range(nobj):
        for item in (0, 2, 1):
            out += struct.pack("<III", i, item, 1)
    return bytes(out)

# ---------------------------------------------------------------- run 规划
def collect_runs(blocks, order="seq"):
    """把每个色块内的 run 抽成一条待生成折线：[(block_idx, color, pts)]。

    注意：这里**不合并 run**——每一个 run 之后各生成一个元素，块内 trim/jump 处
    不会再有连线。
    """
    runs = []
    for bi, blk in enumerate(blocks):
        rs = [list(r) for r in blk["runs"] if len(r) >= 2]
        if order == "nn":
            rs = dl.order_runs_nn(rs)
        for r in rs:
            runs.append(dict(block=bi, color=blk["color"], pts=r))
    return runs


def allocate(runs, budget):
    """按 run 长度比例分配点数；budget<=0 = 全量保留源点。"""
    lens = [len(r["pts"]) for r in runs]
    total = sum(lens)
    if budget <= 0 or total <= budget:
        return lens[:]
    n = len(runs)
    floor = MIN_PTS * n
    if budget < floor:
        raise SystemExit("--budget %d 太小：%d 个 run 每个至少 %d 点，最少要 %d"
                         % (budget, n, MIN_PTS, floor))
    extra = budget - floor
    alloc = [min(L, MIN_PTS + int(round(extra * L / float(total))))
             for L, L2 in zip(lens, lens)]
    guard = 0
    while sum(alloc) > budget and guard < 100000:
        i = max(range(n), key=lambda k: alloc[k])
        if alloc[i] <= MIN_PTS:
            break
        alloc[i] -= 1
        guard += 1
    guard = 0
    while sum(alloc) < budget and guard < 100000:
        cand = [k for k in range(n) if alloc[k] < lens[k]]
        if not cand:
            break
        i = max(cand, key=lambda k: lens[k] - alloc[k])
        alloc[i] += 1
        guard += 1
    return alloc


def resample(run_pts, n):
    """把 run 采样到 n 点（保留首尾；n>=len 时原样返回）。"""
    if n >= len(run_pts):
        return list(run_pts)
    return dl._uniform_in_run(run_pts, n)


def ensure_min_points(pts, min_pts=MIN_PTS):
    """Ensure a polyline has at least min_pts vertices by linear subdivision.

    PE-DESIGN stores (n - delta) at +0x12E/+0x13A; when n <= delta the derived
    count hits 0 or wraps u16 and can crash PE-DESIGN on open.
    """
    pts = list(pts)
    if len(pts) >= min_pts or len(pts) < 2:
        return pts
    segs = len(pts) - 1
    need = min_pts - 1
    out = []
    for i in range(need):
        t = i * segs / float(need)
        idx = min(int(t), segs - 1)
        frac = t - idx
        x0, y0 = pts[idx]
        x1, y1 = pts[idx + 1]
        out.append((int(round(x0 + (x1 - x0) * frac)), int(round(y0 + (y1 - y0) * frac))))
    out.append(pts[-1])
    return out


def split_points(pts, maxp):
    """超长折线折半拆成多段（相邻段共享端点，保持连续），每段 <= maxp 点。"""
    if maxp < 4 or len(pts) <= maxp:
        return [list(pts)]
    mid = len(pts) // 2
    return split_points(pts[:mid + 1], maxp) + split_points(pts[mid:], maxp)


# ---------------------------------------------------------------- 自检
def selfcheck(path, ns, delta, cids):
    """用 split_elements 反解，逐项核对公式（三件套 a）。"""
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
    chk(not bad, "体长 == 0x142+2+14n", "; ".join(bad[:6]))
    badc = []
    for i, e in enumerate(p["elems"]):
        want = (ns[i] - delta) & 0xFFFF
        for off in (ATTR_CNT_OFF1, ATTR_CNT_OFF2):
            got = struct.unpack_from("<H", d, e["body_off"] + off)[0]
            if got != want:
                badc.append("e%d@0x%X=%d(want %d)" % (i, off, got, want))
    chk(not badc, "派生计数 0x12E/0x13A == n-%d" % delta, "; ".join(badc[:6]))
    short = [i for i, n_pts in enumerate(ns) if n_pts < MIN_PTS]
    chk(not short, "每元素点数 >= %d（避免派生计数归零）" % MIN_PTS,
        "过短元素: %s" % short[:6] if short else "")
    badk = []
    for i, e in enumerate(p["elems"]):
        got = struct.unpack_from("<H", d, e["body_off"] + COLOR_OFF)[0]
        if got != cids[i]:
            badk.append("e%d=%d(want %d)" % (i, got, cids[i]))
    chk(not badk, "元素色号 +0x2E == 所属色块下标", "; ".join(badk[:6]))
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


# ---------------------------------------------------------------- CLI
def main(argv=None):
    ap = argparse.ArgumentParser(description="#PES0090 生成器：每 run 一个 CEmbLine 对象")
    ap.add_argument("--in", dest="src", required=True, help="源设计 .pes（任意 pyembroidery 可读格式）")
    ap.add_argument("--out", required=True, help="输出 #PES0090 .pes")
    ap.add_argument("--template", default=TEMPLATE, help="模板（取属性头/头/PEC）")
    ap.add_argument("--budget", type=int, default=0,
                    help="总点数预算，0 = 全量保留源点（缺省）")
    ap.add_argument("--max-points", dest="max_points", type=int, default=200,
                    help="单元素点数上限，超长 run 折半拆分（缺省 200）")
    ap.add_argument("--colors", default=None, help="逗号分隔 #RRGGBB（1 个=全部同色；或每色块一个）")
    ap.add_argument("--palette-from-design", action="store_true",
                    help="用源设计线程表颜色（缺省行为，显式开关）")
    ap.add_argument("--order", default="seq", choices=("seq", "nn"),
                    help="块内 run 顺序：seq 原序（缺省）/ nn 贪心最近邻")
    ap.add_argument("--place", default="affine", choices=("affine", "abs"),
                    help="affine = 点写局部坐标 + 仿射平移（缺省）/ abs = 点写绝对坐标")
    ap.add_argument("--margin", type=int, default=8, help="bbox2 外扩量（0.1mm）")
    ap.add_argument("--preview", default=None, help="输出预览 PNG")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)

    meta = load_template_meta(a.template)
    attr, delta, pec_blob = meta["attr"], meta["delta"], meta["pec"]

    blocks, pat = dl.load_blocks(a.src)
    nblk = len(blocks)
    if a.colors:
        cols = [c.strip() for c in a.colors.split(",") if c.strip()]
        if len(cols) == 1:
            cols = cols * nblk
        elif len(cols) != nblk:
            raise SystemExit("--colors 给了 %d 个，色块有 %d 个（只能 1 个或与色块数相同）"
                             % (len(cols), nblk))
        for c in cols:
            if len(c.lstrip("#")) != 6:
                raise SystemExit("颜色格式应为 #RRGGBB: %r" % c)
    else:
        cols = ["#%06X" % (b["color"] & 0xFFFFFF) for b in blocks]

    header = rebake_header(meta, cols)

    runs = collect_runs(blocks, a.order)
    alloc = allocate(runs, a.budget)
    dbox = dl.design_bbox(blocks)
    tx, ty = target_offset(dbox)

    elems = []          # [(pts, color_id, block_idx, run_idx)]
    for ri, (run, want) in enumerate(zip(runs, alloc)):
        pts = resample(run["pts"], want)
        if a.place == "abs":
            pts = [(x + tx, y + ty) for x, y in pts]
        for chunk in split_points(pts, a.max_points):
            chunk = ensure_min_points(chunk, MIN_PTS)
            elems.append((chunk, run["block"], ri))

    out = bytearray(header)
    out += struct.pack("<H", len(elems))
    ns, cids = [], []
    for k, (pts, cid, _ri) in enumerate(elems):
        out += build_element(k == 0, attr, pts, delta, cid, (tx, ty), a.margin, a.place)
        ns.append(len(pts))
        cids.append(cid)
    out += build_tail(len(elems))
    pec_off = len(out)
    out += pec_blob
    struct.pack_into("<I", out, 8, pec_off)
    Path(a.out).write_bytes(bytes(out))

    if not a.quiet:
        print("模板      : %s  (delta=%d, 属性头 CEmbLine)" % (a.template, delta))
        print("源设计    : %s" % a.src)
        print("设计 bbox : %d..%d x %d..%d  (%.1f x %.1f mm)"
              % (dbox[0], dbox[2], dbox[1], dbox[3],
                 (dbox[2] - dbox[0]) / 10.0, (dbox[3] - dbox[1]) / 10.0))
        print("平移      : (%d, %d)" % (tx, ty))
        print("色块/run  : %d 色块 / %d run -> %d 元素（%d 源点 -> %d 点）"
              % (nblk, len(runs), len(elems), sum(len(r["pts"]) for r in runs), sum(ns)))
        print("输出      : %s  (%d B, PEC=0x%X)" % (a.out, len(out), pec_off))
        print("")
        print("  #  色块  线名/rgb       n      bbox mm")
        p0 = 0
        for bi, blk in enumerate(blocks):
            idx = [k for k, e in enumerate(elems) if e[1] == bi]
            if not idx:
                continue
            b0, b1 = idx[0], idx[-1]
            xs = [pt[0] + (tx if a.place == "affine" else 0)
                  for k in idx for pt in elems[k][0]]
            ys = [pt[1] + (ty if a.place == "affine" else 0)
                  for k in idx for pt in elems[k][0]]
            print("  B%-2d %-3d  %-12s %5d  %6.1f..%6.1f x %6.1f..%6.1f"
                  % (bi, len(idx), blk["name"][:12], sum(ns[k] for k in idx),
                     min(xs) / 10.0, max(xs) / 10.0, min(ys) / 10.0, max(ys) / 10.0))
            p0 += len(idx)
        print("")
    ok, rep = selfcheck(a.out, ns, delta, cids)
    if not a.quiet:
        print("自检:")
        for rline in rep:
            print(rline)
    print("SELFCHECK %s  (count=%d elems=%d)" % ("PASS" if ok else "FAIL", len(ns), len(elems)))
    if a.preview and not ok:
        print("自检失败，跳过预览")
    elif a.preview:
        paths = []
        for (pts, cid, _ri) in elems:
            col = int(cols[cid].lstrip("#"), 16)
            paths.append((col, [(x + (tx if a.place == "affine" else 0),
                                 y + (ty if a.place == "affine" else 0)) for x, y in pts]))
        dl.render(paths, a.preview)
        print("preview   : %s" % a.preview)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())