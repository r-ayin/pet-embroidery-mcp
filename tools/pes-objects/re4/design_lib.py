#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""design_lib.py -- 读源设计(pyembroidery) + 色块/子路径抽取 + 抽稀 + 预览渲染。

坐标一律用 PES 设计坐标 = 0.1 mm。
"""
import pyembroidery
from PIL import Image, ImageDraw

SRC = "/mnt/c/Users/admin/Downloads/kiss-hybrid-v6-final/kiss-v6-final.pes"


# ---------------------------------------------------------------- 读源
def load_blocks(path=SRC):
    """返回 [dict(color=..., runs=[[(x,y),...],...], pts=N)]，runs 按 trim/jump 断开。"""
    p = pyembroidery.read(path)
    blocks = []
    runs = []
    cur = []
    for x, y, c in p.stitches:
        if c == pyembroidery.STITCH:
            cur.append((x, y))
        elif c in (pyembroidery.JUMP, pyembroidery.TRIM):
            if cur:
                runs.append(cur)
                cur = []
        elif c == pyembroidery.COLOR_CHANGE:
            if cur:
                runs.append(cur)
                cur = []
            blocks.append(dict(runs=runs, pts=sum(len(r) for r in runs)))
            runs = []
        elif c == pyembroidery.END:
            if cur:
                runs.append(cur)
                cur = []
    if cur:
        runs.append(cur)
    if runs:
        blocks.append(dict(runs=runs, pts=sum(len(r) for r in runs)))

    threads = p.threadlist
    for i, b in enumerate(blocks):
        t = threads[i] if i < len(threads) else None
        b["color"] = (t.color & 0xFFFFFF) if t else 0x808080
        b["name"] = getattr(t, "description", "") if t else ""
    return blocks, p


def bbox(points):
    xs = [q[0] for q in points]
    ys = [q[1] for q in points]
    return min(xs), min(ys), max(xs), max(ys)


def design_bbox(blocks):
    allp = [q for b in blocks for r in b["runs"] for q in r]
    return bbox(allp)


# ---------------------------------------------------------------- 子路径排序
def order_runs_nn(runs):
    """贪心最近邻排序子路径，减小连接段长度。"""
    if len(runs) <= 2:
        return list(runs)
    remaining = list(range(1, len(runs)))
    out = [list(runs[0])]
    cur_end = runs[0][-1]
    while remaining:
        best = None
        bestd = None
        for k in remaining:
            r = runs[k]
            for rev in (False, True):
                a = r[-1] if rev else r[0]
                d = (a[0] - cur_end[0]) ** 2 + (a[1] - cur_end[1]) ** 2
                if bestd is None or d < bestd:
                    bestd = d
                    best = (k, rev)
        k, rev = best
        r = list(reversed(runs[k])) if rev else list(runs[k])
        out.append(r)
        cur_end = r[-1]
        remaining.remove(k)
    return out


# ---------------------------------------------------------------- 抽稀
def _uniform_in_run(run, n):
    """在单条 run 内均匀取 <= n 点（保留首尾）。"""
    if n >= len(run):
        return list(run)
    if n <= 1:
        return [run[0]]
    if n == 2:
        return [run[0], run[-1]]
    step = (len(run) - 1) / float(n - 1)
    return [run[int(round(i * step))] for i in range(n)]


def path_uniform(runs, budget):
    """按 run 长度比例分配预算，run 内均匀采样；run 端点保留。"""
    runs = [r for r in runs if r]
    if not runs:
        return []
    total = sum(len(r) for r in runs)
    if total <= budget:
        return [q for r in runs for q in r]
    # 每条 run 至少 2 点（首尾），其余按长度比例分配
    base = 2 * len(runs)
    if base > budget:
        # run 太多，只保留最长的一些 run（每 run 2 点）
        order = sorted(range(len(runs)), key=lambda i: -len(runs[i]))[: budget // 2]
        order.sort()
        return [q for i in order for q in (runs[i][0], runs[i][-1])]
    extra = budget - base
    lens = [len(r) for r in runs]
    tot = float(sum(lens))
    alloc = []
    for L in lens:
        n = 2 + int(round(extra * L / tot))
        alloc.append(max(2, min(L, n)))
    # 修正总数
    while sum(alloc) > budget:
        i = alloc.index(max(alloc))
        alloc[i] -= 1
    pts = []
    for r, n in zip(runs, alloc):
        pts.extend(_uniform_in_run(r, n))
    return pts


def _dp(points, tol):
    """Douglas-Peucker（迭代实现）。"""
    if len(points) < 3:
        return list(points)
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    t2 = tol * tol
    while stack:
        a, b = stack.pop()
        if b <= a + 1:
            continue
        x1, y1 = points[a]
        x2, y2 = points[b]
        dx = x2 - x1
        dy = y2 - y1
        L2 = dx * dx + dy * dy
        imax = -1
        dmax = -1.0
        for i in range(a + 1, b):
            px, py = points[i]
            if L2 <= 1e-12:
                d = (px - x1) ** 2 + (py - y1) ** 2
            else:
                t = ((px - x1) * dx + (py - y1) * dy) / L2
                t = 0.0 if t < 0 else (1.0 if t > 1 else t)
                qx = x1 + t * dx
                qy = y1 + t * dy
                d = (px - qx) ** 2 + (py - qy) ** 2
            if d > dmax:
                dmax = d
                imax = i
        if imax >= 0 and dmax > t2:
            keep[imax] = True
            stack.append((a, imax))
            stack.append((imax, b))
    return [p for p, k in zip(points, keep) if k]


def path_dp(runs, budget):
    """把所有 run 串成一条折线，用 DP 简化到 <= budget 点。"""
    pts = [q for r in runs for q in r]
    if len(pts) <= budget:
        return pts
    lo, hi = 0.0, 200.0
    best = None
    for _ in range(22):
        mid = (lo + hi) / 2.0
        s = _dp(pts, mid)
        if len(s) <= budget:
            best = s
            hi = mid
        else:
            lo = mid
    return best if best else _dp(pts, hi)


def make_path(runs, budget=200, mode="uniform", order="nn"):
    rs = order_runs_nn(runs) if order == "nn" else [r for r in runs if r]
    if mode == "uniform":
        return path_uniform(rs, budget)
    if mode == "dp":
        return path_dp(rs, budget)
    raise SystemExit("未知 mode: %s" % mode)


# ---------------------------------------------------------------- 预览
def render(paths, out_png, w=900, flip_y=False, stroke=2, bg=(255, 255, 255), pad=30):
    """paths = [(color_int, [(x,y),...]), ...] 设计坐标 0.1mm。"""
    allp = [q for _, pts in paths for q in pts]
    x0, y0, x1, y1 = bbox(allp)
    bw = max(1, x1 - x0)
    bh = max(1, y1 - y0)
    scale = (w - 2 * pad) / float(bw)
    h = int(bh * scale) + 2 * pad
    img = Image.new("RGB", (w, h), bg)
    dr = ImageDraw.Draw(img)
    for color, pts in paths:
        c = ((color >> 16) & 0xFF, (color >> 8) & 0xFF, color & 0xFF)
        if sum(c) < 90:
            c = (20, 20, 20)
        xy = []
        for x, y in pts:
            px = pad + (x - x0) * scale
            py = pad + ((y1 - y) if flip_y else (y - y0)) * scale
            xy.append((px, py))
        if len(xy) >= 2:
            dr.line(xy, fill=c, width=stroke, joint="curve")
    img.save(out_png)
    return out_png, (x0, y0, x1, y1)
