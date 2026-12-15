#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_v9_regions.py -- Stage-3 colour regions -> PES v9 native filled objects.

One CEmbLine element per colour region.  The 0x142-byte attribute header is
cloned from a *closed fill* CEmbLine found in a real PE-DESIGN sample (the
'auto punch' object: all point flags 0, +0x02A = 1, +0x074 = 2, closed ring).
Only the fields below are rewritten; everything else is inherited byte for
byte, so unknown semantics (+0x066 stitch code, +0x072 underlay, +0x02A
stroke switch, +0x094, ...) stay exactly as the sample wrote them.

Rewritten per object (live-verified on PE-DESIGN NEXT 9.x):
  +0x000  8 x i16   RECT1 tight bbox / RECT2 grown by the template margin
  +0x010  6 x f32   affine m0..m3 = template, m4/m5 = global page translation
  +0x02E  u16       outline thread-table index (0 based)
  +0x076  u16       fill density: round(10 / density_mm) (4.5 lines/mm -> 45)
  +0x094  u16       fill direction angle: round(angle_deg) % 360 (degrees)
  +0x096  u16       fill thread-table index (0 based)
  +0x12E  u16+f32   end anchor (n - delta1, 1.0f)
  +0x134  u16+f32   entry anchor (0, 0.0f) -- reset so template index never exceeds n
  +0x13A  u16+f32   exit anchor (0, 0.0f for fill; n - delta2, 1.0f for outline)
  +0x142  u16       n point groups, each 7 x i16 (x, y, x, y, x, y, flag)

Container (same formula as re4/re6, verified by split_elements_v2):
  [template header with rebuilt thread table][u16 N][N elements]
  [16 zero bytes + 3N rows (object_id, item, 1), item order 0,2,1][template PEC]

Usage::

    python build_v9_regions.py \
        --svg design_editable.svg --regions regions.json \
        --template tutorial_6-autopunch.pes --out regions.pes

    # subset / escape hatches
    python build_v9_regions.py ... --limit 3 --max-points 400 --place abs
"""
from __future__ import annotations

import argparse
import json
import struct
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 're2'))
sys.path.insert(0, str(REPO / 're5'))
sys.path.insert(0, str(REPO / 're8'))
import split_elements as se          # noqa: E402
import split_elements_v2 as se2      # noqa: E402
import color_map as cm               # noqa: E402
import region_geometry as rg         # noqa: E402

HEADER_LEN = 0x142
COUNT_OFF = 0x142
GROUP_LEN = 14
NEW_TAG = 0xFFFF
REF_TAG = 0x8001
RECT1_OFF = 0x000
RECT2_OFF = 0x008
AFF_OFF = 0x010
COLOR_OFF = 0x02E
FILL_DENSITY_OFF = 0x076
FILL_ANGLE_OFF = 0x094
FILL_COLOR_OFF = 0x096
FILL_STITCH_LEN_OFF = 0x098
CNT1_OFF = 0x12E
CNT1_T_OFF = 0x130
CNT_ENTRY_OFF = 0x134
CNT2_OFF = 0x13A


def u16(d, off):
    return struct.unpack_from('<H', d, off)[0]


# ---------------------------------------------------------------- template
def _points(d, body_off, n):
    pts = []
    p = body_off + HEADER_LEN + 2
    for _ in range(n):
        pts.append(struct.unpack_from('<6hH', d, p))
        p += GROUP_LEN
    return pts


def _closure_ratio(pts):
    """first->last distance divided by the polyline length (0 == ring closed)."""
    if len(pts) < 3:
        return 9.9
    def seg(a, b):
        return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5
    length = sum(seg(pts[i], pts[i + 1]) for i in range(len(pts) - 1))
    if length <= 0:
        return 9.9
    return seg(pts[0], pts[-1]) / length


def _signed_area(pts):
    s = 0.0
    for i in range(len(pts)):
        x0, y0 = pts[i][0], pts[i][1]
        x1, y1 = pts[(i + 1) % len(pts)][0], pts[(i + 1) % len(pts)][1]
        s += x0 * y1 - x1 * y0
    return s / 2.0


def parse_any(path):
    """Parse with re2 (fixed formulas) and fall back to split_elements_v2."""
    try:
        p = se.parse(path)
        elems = [(e['tag_off'], e['body_off'], e['body_len'], e['kind'], e['cls'])
                 for e in p['elems']]
        return dict(data=p['data'], elems=elems, count=p['count'],
                    table_start=p['table_start'], pec=p['pec'],
                    residual=p['residual'], tail_end=p['tail_end'],
                    classes=p['classes'], parser='re2')
    except Exception as exc1:
        try:
            q = se2.parse(path)
        except Exception as exc2:
            raise SystemExit('模板既不能被 re2 也不能被 v2 解析: %s / %s' % (exc1, exc2))
        end = q['elems'][-1][1] + q['elems'][-1][2]
        return dict(data=q['data'], elems=q['elems'], count=q['count'],
                    table_start=q['table_start'], pec=q['pec'],
                    residual=(end, q['table_start']), tail_end=end,
                    classes=q['classes'], parser='v2')


def load_template(path, cls, elem_index=None, min_points=8):
    """Return the cloned attribute header + the facts reverse-engineered from it."""
    p = parse_any(path)
    d = p['data']
    cands = []
    for idx, (tag_off, body_off, blen, kind, name) in enumerate(p['elems']):
        if name != cls:
            continue
        n = u16(d, body_off + COUNT_OFF)
        if HEADER_LEN + 2 + GROUP_LEN * n > blen:
            continue
        pts = _points(d, body_off, n)
        flags = sorted(set(q[6] for q in pts))
        cands.append(dict(index=idx, body_off=body_off, n=n, pts=pts, flags=flags,
                          f02a=u16(d, body_off + 0x02A),
                          f02c=u16(d, body_off + 0x02C),
                          f074=u16(d, body_off + 0x074),
                          f066=u16(d, body_off + 0x066),
                          closure=_closure_ratio(pts), area=_signed_area(pts)))
    if not cands:
        raise SystemExit('模板 %s 里没有 %s 元素' % (path, cls))

    if elem_index is not None:
        chosen = [c for c in cands if c['index'] == elem_index]
        if not chosen:
            raise SystemExit('模板里第 %d 个元素不是 %s（同族元素: %s）'
                             % (elem_index, cls, [c['index'] for c in cands]))
        fill = chosen[0]
        why = 'explicit --template-elem'
    else:
        # 真实榻榻米填充对象：+0x02A=0（无描边）、+0x02C=1（开启区域填充）、点 flag 为 0x11/0x19。
        # flag 全 0 且 +0x02A=1, +0x02C=0 的元素（如 tutorial_6 e12）是勾边轮廓，不是面填充。
        pool = [c for c in cands
                if c['f02a'] == 0 and c['f02c'] == 1
                and c['flags'] and set(c['flags']) <= {17, 25}
                and c['closure'] < 0.25 and c['n'] >= min_points]
        if not pool:
            # 兜底：若样本只有闭合无描边填充元素（任意 flag），仍优先 +0x02A=0, +0x02C=1
            pool = [c for c in cands
                    if c['f02a'] == 0 and c['f02c'] == 1
                    and c['closure'] < 0.25 and c['n'] >= min_points]
        if not pool:
            raise SystemExit(
                '模板 %s 里找不到「闭合填充」%s（判据: +0x02A=0, +0x02C=1, closure<0.25, n>=%d）。\n'
                '候选: %s' % (path, cls, min_points,
                              ', '.join('e%d n=%d flags=%s 2a=%d 2c=%d 74=%d clo=%.3f'
                                        % (c['index'], c['n'], c['flags'], c['f02a'],
                                           c['f02c'], c['f074'], c['closure'])
                                        for c in cands[:12])))
        # 优先选 +0x13A == 0（入口段恒为 0）且点数多、面积大的真实面填充对象（如 e02）
        fill = max(pool, key=lambda c: (u16(d, c['body_off'] + CNT2_OFF) == 0, c['n'], abs(c['area'])))
        why = ('auto: +0x02A=%d, +0x02C=%d, flags=%s, n=%d'
               % (fill['f02a'], fill['f02c'], fill['flags'], fill['n']))

    b = fill['body_off']
    attr = bytes(d[b:b + HEADER_LEN])
    n = fill['n']
    raw_cnt1 = u16(attr, CNT1_OFF)
    raw_cnt2 = u16(attr, CNT2_OFF)
    delta1 = n - raw_cnt1
    # 填充对象的 +0x13A（入口段索引）常恒为 0，不能按 n - delta2 反推（否则 n < 模板点数时会 u16 下溢）
    cnt2_fixed_zero = (raw_cnt2 == 0)
    delta2 = 0 if cnt2_fixed_zero else (n - raw_cnt2)
    if not (0 <= delta1 <= 8 and (cnt2_fixed_zero or 0 <= delta2 <= 8)):
        raise SystemExit('模板派生计数反推失败: n=%d 0x12E=%d 0x13A=%d'
                         % (n, raw_cnt1, raw_cnt2))
    r1 = struct.unpack_from('<4h', attr, RECT1_OFF)
    r2 = struct.unpack_from('<4h', attr, RECT2_OFF)
    margin = (r1[0] - r2[0], r1[1] - r2[1], r2[2] - r1[2], r2[3] - r1[3])
    aff = struct.unpack_from('<6f', attr, AFF_OFF)
    flags = [q[6] for q in fill['pts']]

    # target page box: union of every shape rect2 in the template
    boxes = []
    for idx, (tag_off, body_off, blen, kind, name) in enumerate(p['elems']):
        if name != cls:
            continue
        rr = struct.unpack_from('<4h', d, body_off + RECT2_OFF)
        if rr[2] > rr[0] and rr[3] > rr[1]:
            boxes.append(rr)
    box = (min(b[0] for b in boxes), min(b[1] for b in boxes),
           max(b[2] for b in boxes), max(b[3] for b in boxes)) if boxes else None

    return dict(path=str(path), parser=p['parser'], index=fill['index'],
                why=why, n=n, attr=attr, delta1=delta1, delta2=delta2,
                cnt2_fixed_zero=cnt2_fixed_zero,
                margin=margin, aff=aff, point_flags=flags,
                area=fill['area'], closure=fill['closure'],
                template_box=box, data=d, header_len=p['elems'][0][0] - 2,
                pec=bytes(d[p['pec']:]), pec_off=p['pec'],
                all_flags=sorted(set(q[6] for c in cands for q in c['pts'])))


# ---------------------------------------------------------------- header
def rebake_header(meta, colors):
    """Rebuild the header thread table so colour i is exactly colors[i]."""
    d = meta['data']
    try:
        t = cm.parse_thread_table(d)
    except ValueError:
        raise SystemExit(
            '模板 %s 的 PES 头里没有 re5 口径的线程表（#PES0090 线程记录），'
            '换一个含线程表的样本（如 tutorial_6-autopunch.pes）' % meta['path'])
    header_len = meta['header_len']
    if t['end'] != header_len:
        raise SystemExit('模板线程表止于 0x%X，对象数起点在 0x%X' % (t['end'], header_len))
    recs = [cm.make_record('%03d' % (800 + i), colors[i].lstrip('#').upper(),
                           'C%d' % (i + 1)) for i in range(len(colors))]
    blob = b''.join(recs)
    header = bytes(d[:t['count_off']]) + struct.pack('<H', len(colors)) + blob
    # 头长可以变（记录数变了），但线程表必须正好止于对象数 u16 之前
    probe = cm.parse_thread_table(header + b'\x00\x00')
    if probe['end'] != len(header) or probe['count'] != len(colors):
        raise SystemExit('重烤线程表失败: end=0x%X len=0x%X count=%d'
                         % (probe['end'], len(header), probe['count']))
    return header, t


# ---------------------------------------------------------------- subpaths
def _split_subpaths(d):
    """Split an M/L/Z path into contour lists (absolute coordinates only)."""
    import re
    toks = re.findall(r'[MLZmlz]|-?\d+(?:\.\d+)?', d or '')
    out = []
    cur = []
    nums = []
    for tok in toks:
        if tok in 'MLml':
            if len(nums) >= 2:
                cur.append((nums[-2], nums[-1]))
            nums = []
            if tok in 'Mm' and cur:
                out.append(cur)
                cur = []
        elif tok in 'Zz':
            if cur:
                out.append(cur)
                cur = []
            nums = []
        else:
            nums.append(float(tok))
            if len(nums) == 2:
                cur.append((nums[0], nums[1]))
                nums = []
    if cur:
        out.append(cur)
    return [c for c in out if len(c) >= 3]


def _poly_area_abs(pts):
    return abs(_signed_area(pts))


def _point_in_poly(pt, poly):
    """Ray-casting point-in-polygon test for filtering interior hole subpaths."""
    x, y = pt
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / ((yj - yi) + 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _group_outer_with_holes(contours):
    """Group a path's subpaths into [(outer, [hole, ...]), ...] via even-odd nesting."""
    if len(contours) <= 1:
        return [(c, []) for c in contours]
    areas = [_poly_area_abs(c) for c in contours]
    depths = []
    parents = []
    for i, c in enumerate(contours):
        probe = c[0]
        enclosing = []
        for j, other in enumerate(contours):
            if i == j or areas[j] <= areas[i]:
                continue
            if _point_in_poly(probe, other):
                enclosing.append(j)
        depths.append(len(enclosing))
        # Immediate parent is the smallest enclosing contour
        parent = min(enclosing, key=lambda j: areas[j]) if enclosing else -1
        parents.append(parent)

    groups = {}
    order = []
    for i, c in enumerate(contours):
        if depths[i] % 2 == 0:
            groups[i] = (c, [])
            order.append(i)
    for i, c in enumerate(contours):
        if depths[i] % 2 == 1:
            p = parents[i]
            if p in groups:
                groups[p][1].append(c)
    if not order:
        best = max(range(len(contours)), key=lambda i: areas[i])
        return [(contours[best], [])]
    return [groups[i] for i in order]


def _filter_outer_subpaths(contours):
    """Drop interior hole rings contained inside a larger contour of the same path."""
    return [outer for outer, _holes in _group_outer_with_holes(contours)]


def _split_polygon_with_holes(outer, holes, *, min_hole_area_mm2=1.5, max_depth=6):
    """Split a filled polygon with interior holes into hole-free simple polygons.

    PE-DESIGN v9 CEmbLine elements only represent simple single-ring polygons.
    When a filled region contains significant interior holes (>= min_hole_area_mm2),
    we rasterize (outer - holes) and recursively slice through the largest hole's
    pole of inaccessibility along the narrowest foreground bridge, keeping a tiny
    (~0.15 mm) overlap across the solid bridge so pull compensation never opens a seam.
    """
    sig_holes = [h for h in holes if _poly_area_abs(h) >= min_hole_area_mm2]
    if not sig_holes:
        return [outer], 0
    try:
        import cv2
        import numpy as np
    except Exception:  # noqa: BLE001
        return [outer], 0

    xs = [p[0] for p in outer]
    ys = [p[1] for p in outer]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    w_mm = max_x - min_x
    h_mm = max_y - min_y
    if w_mm <= 1e-4 or h_mm <= 1e-4:
        return [outer], 0

    # 12 px/mm (~0.083 mm/px, finer than PES 0.1 mm grid), capped at 1400 px
    ppm = min(12.0, 1400.0 / max(w_mm, h_mm))
    ppm = max(ppm, 4.0)
    pad = 4
    img_w = int(round(w_mm * ppm)) + 2 * pad + 2
    img_h = int(round(h_mm * ppm)) + 2 * pad + 2
    if img_w < 8 or img_h < 8 or img_w > 2000 or img_h > 2000:
        return [outer], 0

    def to_px(ring):
        arr = np.array(
            [[int(round((x - min_x) * ppm)) + pad, int(round((y - min_y) * ppm)) + pad]
             for x, y in ring],
            dtype=np.int32,
        )
        return arr.reshape((-1, 1, 2))

    mask = np.zeros((img_h, img_w), dtype=np.uint8)
    cv2.fillPoly(mask, [to_px(outer)], 255)
    for h in sig_holes:
        cv2.fillPoly(mask, [to_px(h)], 0)

    min_hole_px2 = min_hole_area_mm2 * ppm * ppm
    min_piece_px2 = max(9.0, 0.20 * ppm * ppm)
    approx_eps = max(0.65, 0.08 * ppm)
    desired_ov = max(1, int(round(0.15 * ppm)))
    pieces = []

    def emit_simple(submask):
        cnts, _ = cv2.findContours(submask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for cnt in cnts:
            if cv2.contourArea(cnt) < min_piece_px2:
                continue
            approx = cv2.approxPolyDP(cnt, approx_eps, True)
            if len(approx) < 3:
                approx = cnt
            ring = [
                ((float(pt[0][0]) - pad) / ppm + min_x,
                 (float(pt[0][1]) - pad) / ppm + min_y)
                for pt in approx
            ]
            if len(ring) >= 3 and _poly_area_abs(ring) >= 0.15:
                pieces.append(ring)

    def recurse(submask, depth):
        cnts, hier = cv2.findContours(submask, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
        if not cnts or hier is None:
            return
        h_arr = hier[0]
        hole_idxs = [
            idx for idx in range(len(cnts))
            if h_arr[idx][3] >= 0 and cv2.contourArea(cnts[idx]) >= min_hole_px2
        ]
        if not hole_idxs or depth >= max_depth:
            emit_simple(submask)
            return

        # Pick the largest remaining hole and find its pole of inaccessibility
        h_idx = max(hole_idxs, key=lambda idx: cv2.contourArea(cnts[idx]))
        hcnt = cnts[h_idx]
        hx, hy, hw, hh = cv2.boundingRect(hcnt)
        hole_mask = np.zeros((hh + 2, hw + 2), dtype=np.uint8)
        shifted = hcnt.copy()
        shifted[:, 0, 0] -= (hx - 1)
        shifted[:, 0, 1] -= (hy - 1)
        cv2.drawContours(hole_mask, [shifted], -1, 255, thickness=-1)
        dist = cv2.distanceTransform(hole_mask, cv2.DIST_L2, 5)
        _min_v, max_r, _min_loc, max_loc = cv2.minMaxLoc(dist)
        cx = hx - 1 + max_loc[0]
        cy = hy - 1 + max_loc[1]
        cx = max(1, min(img_w - 2, cx))
        cy = max(1, min(img_h - 2, cy))

        # Cut along the axis with shorter foreground bridge (minimal seam length)
        v_span = int(np.count_nonzero(submask[:, cx]))
        h_span = int(np.count_nonzero(submask[cy, :]))
        ov = min(desired_ov, max(0, int(max_r) - 1))

        total_px = int(np.count_nonzero(submask))
        if v_span <= h_span:
            m1 = submask.copy()
            m1[:, min(img_w, cx + ov + 1):] = 0
            m2 = submask.copy()
            m2[:, :max(0, cx - ov)] = 0
        else:
            m1 = submask.copy()
            m1[min(img_h, cy + ov + 1):, :] = 0
            m2 = submask.copy()
            m2[:max(0, cy - ov), :] = 0

        c1 = int(np.count_nonzero(m1))
        c2 = int(np.count_nonzero(m2))
        if c1 == 0 or c2 == 0 or (c1 >= total_px and c2 >= total_px):
            # Fallback to strict disjoint split through (cx, cy)
            m1 = submask.copy()
            m2 = submask.copy()
            if v_span <= h_span:
                m1[:, cx:] = 0
                m2[:, :cx] = 0
            else:
                m1[cy:, :] = 0
                m2[:cy, :] = 0
            c1 = int(np.count_nonzero(m1))
            c2 = int(np.count_nonzero(m2))
            if c1 == 0 or c2 == 0 or (c1 >= total_px and c2 >= total_px):
                emit_simple(submask)
                return

        recurse(m1, depth + 1)
        recurse(m2, depth + 1)

    recurse(mask, 0)
    if not pieces:
        return [outer], 0
    return pieces, len(sig_holes)


def _centroid_01mm(pts):
    if not pts:
        return (0.0, 0.0)
    sx = sum(p[0] for p in pts)
    sy = sum(p[1] for p in pts)
    n = float(len(pts))
    return (sx / n, sy / n)


def _route_metrics(work):
    """Return (total_jump_travel_mm, color_switches) for an ordered work list."""
    if len(work) <= 1:
        return 0.0, 0
    travel = 0.0
    switches = 0
    prev_c = _centroid_01mm(work[0][1])
    prev_col = work[0][0].thread_hex.upper()
    for r, pts, _si in work[1:]:
        cur_c = _centroid_01mm(pts)
        dx = cur_c[0] - prev_c[0]
        dy = cur_c[1] - prev_c[1]
        travel += (dx * dx + dy * dy) ** 0.5 / 10.0
        col = r.thread_hex.upper()
        if col != prev_col:
            switches += 1
        prev_c = cur_c
        prev_col = col
    return travel, switches


def _optimize_routing(work):
    """Z-layer-preserving same-color batching + centroid greedy nearest-neighbor.

    Preserves strict Z occlusion (z_layer ascending; within the same z_layer,
    fills always come before outline strokes) while collapsing color ping-pong
    and cutting inter-object jump travel.
    """
    if len(work) <= 2:
        t, s = _route_metrics(work)
        return work, dict(travel_before_mm=t, travel_after_mm=t,
                          switches_before=s, switches_after=s)

    travel_before, switches_before = _route_metrics(work)

    # Group strictly by (z_layer, 0 if fill else 1) so occlusion is never violated
    bands = {}
    band_order = []
    for item in work:
        r = item[0]
        key = (r.z_layer, 0 if r.is_fill else 1)
        if key not in bands:
            bands[key] = []
            band_order.append(key)
        bands[key].append(item)
    band_order.sort()

    ordered = []
    cur_pos = None

    for key in band_order:
        items = bands[key]
        by_color = {}
        for item in items:
            col = item[0].thread_hex.upper()
            by_color.setdefault(col, []).append(item)

        remaining_colors = list(by_color.keys())
        while remaining_colors:
            if cur_pos is None:
                # Start with the color holding the largest total polygon area (base anchor)
                best_col = max(
                    remaining_colors,
                    key=lambda c: sum(_poly_area_abs(it[1]) for it in by_color[c]),
                )
            else:
                # Pick the color whose nearest element is closest to current head position
                # (prefer staying on the exact same color as previous band if available!)
                prev_col = ordered[-1][0].thread_hex.upper() if ordered else None
                if prev_col in remaining_colors:
                    best_col = prev_col
                else:
                    def col_dist(c):
                        return min(
                            (p[0] - cur_pos[0]) ** 2 + (p[1] - cur_pos[1]) ** 2
                            for p in (_centroid_01mm(it[1]) for it in by_color[c])
                        )
                    best_col = min(remaining_colors, key=col_dist)

            remaining_colors.remove(best_col)
            pool = [(it, _centroid_01mm(it[1])) for it in by_color[best_col]]

            while pool:
                if cur_pos is None:
                    best_idx = max(range(len(pool)), key=lambda i: _poly_area_abs(pool[i][0][1]))
                else:
                    best_idx = min(
                        range(len(pool)),
                        key=lambda i: (pool[i][1][0] - cur_pos[0]) ** 2
                        + (pool[i][1][1] - cur_pos[1]) ** 2,
                    )
                chosen_item, chosen_pos = pool.pop(best_idx)
                ordered.append(chosen_item)
                cur_pos = chosen_pos

    travel_after, switches_after = _route_metrics(ordered)
    return ordered, dict(
        travel_before_mm=round(travel_before, 1),
        travel_after_mm=round(travel_after, 1),
        switches_before=switches_before,
        switches_after=switches_after,
    )


def _clean_int_ring(pts, min_pts):
    """Deduplicate consecutive integer vertices and pad tiny polygons above delta."""
    dedup = []
    for p in pts:
        if not dedup or dedup[-1] != p:
            dedup.append(p)
    if len(dedup) > 1 and dedup[0] == dedup[-1]:
        dedup.pop()
    if len(dedup) < 3 or _poly_area_abs(dedup) < 1e-6:
        return []
    if len(dedup) >= min_pts:
        return dedup
    segs = len(dedup)
    out = []
    for i in range(min_pts):
        t = i * segs / float(min_pts)
        idx = int(t) % segs
        nxt = (idx + 1) % segs
        frac = t - int(t)
        x0, y0 = dedup[idx]
        x1, y1 = dedup[nxt]
        out.append((int(round(x0 + (x1 - x0) * frac)), int(round(y0 + (y1 - y0) * frac))))
    return out


def load_subpaths_grouped(svg_path):
    """Return {region_id: [(outer, [hole, ...]), ...]} for every <path> with region-id."""
    import xml.etree.ElementTree as ET
    res = {}
    for el in ET.parse(svg_path).iter():
        if not el.tag.endswith('path'):
            continue
        rid = None
        for k, v in el.attrib.items():
            if k.endswith('region-id'):
                rid = v
        if not rid:
            continue
        contours = _split_subpaths(el.get('d', ''))
        if contours:
            res[rid] = _group_outer_with_holes(contours)
    return res


def load_subpaths(svg_path, *, keep_holes=False):
    """Return {region_id: [contour, ...]} for every <path> with region-id."""
    import xml.etree.ElementTree as ET
    res = {}
    for el in ET.parse(svg_path).iter():
        if not el.tag.endswith('path'):
            continue
        rid = None
        for k, v in el.attrib.items():
            if k.endswith('region-id'):
                rid = v
        if not rid:
            continue
        contours = _split_subpaths(el.get('d', ''))
        if contours:
            res[rid] = contours if keep_holes else _filter_outer_subpaths(contours)
    return res


# ---------------------------------------------------------------- points
def _dp(points, tol):
    """Douglas-Peucker, iterative (same algorithm as re4/design_lib)."""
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
        dx, dy = x2 - x1, y2 - y1
        l2 = dx * dx + dy * dy
        imax, dmax = -1, -1.0
        for i in range(a + 1, b):
            px, py = points[i]
            if l2 <= 1e-12:
                dd = (px - x1) ** 2 + (py - y1) ** 2
            else:
                tt = ((px - x1) * dx + (py - y1) * dy) / l2
                tt = 0.0 if tt < 0 else (1.0 if tt > 1 else tt)
                qx, qy = x1 + tt * dx, y1 + tt * dy
                dd = (px - qx) ** 2 + (py - qy) ** 2
            if dd > dmax:
                dmax, imax = dd, i
        if imax >= 0 and dmax > t2:
            keep[imax] = True
            stack.append((a, imax))
            stack.append((imax, b))
    return [p for p, k in zip(points, keep) if k]


def _uniform(points, n):
    if n >= len(points):
        return list(points)
    if n <= 1:
        return [points[0]]
    step = (len(points) - 1) / float(n - 1)
    return [points[int(round(i * step))] for i in range(n)]


def thin(points, max_points):
    """Reduce a polygon to <= max_points vertices (DP first, then uniform)."""
    if len(points) <= max_points:
        return list(points)
    lo, hi = 0.0, 400.0
    best = None
    for _ in range(24):
        mid = (lo + hi) / 2.0
        s = _dp(points, mid)
        if len(s) <= max_points:
            best = s
            hi = mid
        else:
            lo = mid
    if best is None:
        best = _dp(points, hi)
    if len(best) > max_points:
        best = _uniform(best, max_points)
    return best


# ---------------------------------------------------------------- element
def build_element(first, meta, pts, color_id, density, angle, offset,
                  place, close_point, cls, point_flag=None, stroke=False, underlay=None):
    if first:
        head = struct.pack('<HHH', NEW_TAG, 0, len(cls)) + cls.encode('ascii')
    else:
        head = struct.pack('<H', REF_TAG)
    body = bytearray(meta['attr'])
    if stroke:
        # 线迹分区（仅在提示词明确要求勾边/线稿时启用）：
        # 开轮廓平针（+0x02A=1 开启轮廓，+0x02C=1 平针跑针，而非 0=2mm之字缎面）
        # 并关闭区域填充（+0x066=0）与底衬（+0x072=0）。
        struct.pack_into('<H', body, 0x02A, 1)
        struct.pack_into('<H', body, 0x02C, 1)
        struct.pack_into('<H', body, 0x066, 0)
        struct.pack_into('<H', body, 0x072, 0)
    else:
        # 区域填充对象：确保关轮廓（+0x02A=0）、开区域填充（+0x066=1），
        # 这样 PE-DESIGN 中所有对象统一在「区域缝制」面板修改密度/角度/线色。
        struct.pack_into('<H', body, 0x02A, 0)
        struct.pack_into('<H', body, 0x066, 1)
        if underlay is not None:
            struct.pack_into('<H', body, 0x072, 1 if underlay else 0)
    ox, oy = (offset if place == 'affine' else (0, 0))
    xs = [x + ox for x, y in pts]
    ys = [y + oy for x, y in pts]
    r1 = (min(xs), min(ys), max(xs), max(ys))
    m = meta['margin']
    r2 = (r1[0] - m[0], r1[1] - m[1], r1[2] + m[2], r1[3] + m[3])
    struct.pack_into('<8h', body, RECT1_OFF, *(r1 + r2))
    a = meta['aff']
    struct.pack_into('<6f', body, AFF_OFF, a[0], a[1], a[2], a[3], float(ox), float(oy))
    struct.pack_into('<H', body, COLOR_OFF, color_id)
    struct.pack_into('<H', body, FILL_COLOR_OFF, color_id)
    struct.pack_into('<H', body, FILL_DENSITY_OFF, density & 0xFFFF)
    struct.pack_into('<H', body, FILL_ANGLE_OFF, angle & 0xFFFF)
    n = len(pts) + (1 if close_point else 0)
    struct.pack_into('<Hf', body, CNT1_OFF, (n - meta['delta1']) & 0xFFFF, 1.0)
    if meta.get('cnt2_fixed_zero'):
        # Anchor pairs at +0x134 (entry) and +0x13A (exit): reset both segment indices
        # to 0 so a template's entry index (e.g. e02's s1=18) never exceeds n on smaller polygons.
        struct.pack_into('<Hf', body, CNT_ENTRY_OFF, 0, 0.0)
        struct.pack_into('<Hf', body, CNT2_OFF, 0, 0.0)
    else:
        struct.pack_into('<Hf', body, CNT_ENTRY_OFF, 0, 0.0)
        struct.pack_into('<Hf', body, CNT2_OFF, (n - meta['delta2']) & 0xFFFF, 1.0)
    body += struct.pack('<H', n)
    fl = meta['point_flags'][0] if point_flag is None else point_flag
    # When fl has Bezier handle bits (0x11 / 0x19), set handles h1=h2=(x,y) so
    # straight polygon edges stay exact instead of collapsing toward origin (0,0).
    for x, y in pts:
        body += struct.pack('<6hH', x, y, x, y, x, y, fl)
    if close_point:
        x0, y0 = pts[0]
        body += struct.pack('<6hH', x0, y0, x0, y0, x0, y0, fl)
    return head + bytes(body), r1


def build_tail(nobj):
    out = bytearray(16)
    for i in range(nobj):
        for item in (0, 2, 1):
            out += struct.pack('<III', i, item, 1)
    return bytes(out)


# ---------------------------------------------------------------- self check
def selfcheck(path, ns, colors, cids, meta, cls):
    ok = True
    rep = []

    def chk(cond, label, detail=''):
        nonlocal ok
        ok = ok and bool(cond)
        rep.append('  [%s] %s%s' % ('OK' if cond else 'FAIL', label,
                                    ('  ' + detail) if detail else ''))
    try:
        p = parse_any(path)
    except SystemExit as exc:
        return False, ['  [FAIL] 复解析失败: %s' % exc]
    d = p['data']
    n = len(ns)
    chk(p['count'] == n, 'count == %d' % n, '实际 %d' % p['count'])
    chk(len(p['elems']) == n, '元素数 == %d' % n, '实际 %d' % len(p['elems']))
    chk(all(e[4] == cls for e in p['elems']), '全部元素类 = ' + cls)
    bad = []
    for i, e in enumerate(p['elems']):
        want = HEADER_LEN + 2 + GROUP_LEN * ns[i]
        if e[2] != want:
            bad.append('e%d len=%d(want %d)' % (i, e[2], want))
    chk(not bad, '体长 == 0x142+2+14n', '; '.join(bad[:5]))
    badc = []
    for i, e in enumerate(p['elems']):
        got1 = u16(d, e[1] + CNT1_OFF)
        want1 = (ns[i] - meta['delta1']) & 0xFFFF
        if got1 != want1:
            badc.append('e%d@0x%X=%d(want %d)' % (i, CNT1_OFF, got1, want1))
        got2 = u16(d, e[1] + CNT2_OFF)
        want2 = 0 if meta.get('cnt2_fixed_zero') else ((ns[i] - meta['delta2']) & 0xFFFF)
        if got2 != want2:
            badc.append('e%d@0x%X=%d(want %d)' % (i, CNT2_OFF, got2, want2))
    chk(not badc, '派生计数 0x12E/0x13A == n-%d / %s'
        % (meta['delta1'], '0(fixed)' if meta.get('cnt2_fixed_zero') else ('n-%d' % meta['delta2'])),
        '; '.join(badc[:5]))
    badk = []
    for i, e in enumerate(p['elems']):
        got = u16(d, e[1] + COLOR_OFF)
        got_fill = u16(d, e[1] + FILL_COLOR_OFF)
        if got != cids[i] or got_fill != cids[i]:
            badk.append('e%d=+2E:%d/+96:%d(want %d)' % (i, got, got_fill, cids[i]))
    chk(not badk, '元素线色 +0x2E / +0x96 == 线程表下标', '; '.join(badk[:5]))
    a, b = p['residual']
    chk(b - a == 16 + 24 * n, '残块 == 16+24N', '%d (want %d)' % (b - a, 16 + 24 * n))
    chk(p['tail_end'] + (b - a) == p['table_start'], '末元素+残块 == 对象表起点')
    chk(p['table_start'] == p['pec'] - 12 * n, '对象表起点 == PEC-12N',
        '0x%X vs 0x%X' % (p['table_start'], p['pec'] - 12 * n))
    rows_ok = True
    rb = p['tail_end'] + 16
    for i in range(n):
        for k, item in enumerate((0, 2, 1)):
            if struct.unpack_from('<III', d, rb + 12 * (3 * i + k)) != (i, item, 1):
                rows_ok = False
    chk(rows_ok, '对象表 == N*3 行 (id, 0/2/1, 1)')
    try:
        q = se2.parse(path)
        blob = bytearray(d[:q['section_start']])
        blob += struct.pack('<H', q['count'])
        for (tag_off, body_off, L, kind, key) in q['elems']:
            blob += d[tag_off:body_off + L]
        end = q['elems'][-1][1] + q['elems'][-1][2]
        blob += d[end:q['table_start']]
        blob += d[q['table_start']:]
        same = bytes(blob) == d
    except Exception as exc:
        same = False
        rep.append('  [FAIL] split_elements_v2 切分失败: %s' % exc)
    chk(same, 'split_elements_v2 逐字节拼回一致', '%d B' % len(d))
    pec_field = struct.unpack_from('<I', d, 8)[0]
    chk(pec_field == p['pec'] and pec_field < len(d), '头部 +0x08 PEC 偏移自洽',
        '0x%X / %d B' % (pec_field, len(d)))
    try:
        t = cm.parse_thread_table(d)
        got = ['#%s' % r['rgb'].hex().upper() for r in t['recs']]
        chk(got == ['#' + c.lstrip('#').upper() for c in colors],
            '线程表 == %d 个区域颜色' % len(colors))
    except Exception as exc:
        chk(False, '线程表可解析', str(exc))
    return ok, rep


# ---------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser(
        description='Stage-3 colour regions -> PES v9 native filled CEmbLine objects')
    ap.add_argument('--svg', required=True, help='design_editable.svg')
    ap.add_argument('--regions', default=None, help='regions.json（缺省=svg 同目录）')
    ap.add_argument('--template', required=True, help='含闭合填充 CEmbLine 的官方样本')
    ap.add_argument('--out', required=True, help='输出 .pes')
    ap.add_argument('--template-fill-class', default='CEmbLine')
    ap.add_argument('--template-elem', type=int, default=None,
                    help='显式指定模板元素序号（缺省自动挑）')
    ap.add_argument('--max-points', type=int, default=400,
                    help='单区域点数上限（缺省 400；抽稀目标 200~400）')
    ap.add_argument('--place', default='affine', choices=('affine', 'abs'),
                    help='affine = 局部点 + m4/m5 平移（缺省）/ abs = 绝对点')
    ap.add_argument('--offset', default=None,
                    help='页面平移 mm "dx,dy"；缺省=设计居中到模板对象框')
    ap.add_argument('--limit', type=int, default=0, help='只生成前 N 个区域（调试）')
    ap.add_argument('--close-point', action='store_true',
                    help='末点重复首点（模板闭合样本并不重复，缺省不重复）')
    ap.add_argument('--split-subpaths', action='store_true',
                    help='多子路径区域拆成多个元素（默认按外轮廓 + 内洞切分处理）')
    ap.add_argument('--keep-holes', action='store_true',
                    help='配合 --split-subpaths 使用：原样保留内洞子路径不切分也不剔除')
    ap.add_argument('--split-holes', dest='split_holes', action='store_true', default=True,
                    help='将带显著内洞的填充区域布尔切分为无洞简单多边形（默认开）')
    ap.add_argument('--no-split-holes', dest='split_holes', action='store_false')
    ap.add_argument('--min-hole-area', type=float, default=1.5,
                    help='触发布尔切分的最小内洞面积 mm²（缺省 1.5；微孔保留不切）')
    ap.add_argument('--include-strokes', dest='include_strokes', action='store_true', default=True,
                    help='把 fine_line/narrow_satin/satin_border 也写成对象（默认开，全量可编辑）')
    ap.add_argument('--no-strokes', dest='include_strokes', action='store_false')
    ap.add_argument('--stroke-mode', default='fill', choices=('fill', 'outline', 'centerline'),
                    help='线迹分区默认写成区域填充（fill，统一在区域缝制中修改）；提示词显式要求勾边时用 outline')
    ap.add_argument('--stroke-density-scale', type=float, default=1.0,
                    help='线迹分区为 fill 模式时的密度倍数（缺省 1.0，避免细条密度暴涨）')
    ap.add_argument('--route-optimize', dest='route_optimize', action='store_true', default=True,
                    help='同 Z 层内按同色聚合 + 质心最近邻重排以减少跳针与换色（默认开）')
    ap.add_argument('--no-route-optimize', dest='route_optimize', action='store_false')
    ap.add_argument('--point-flag', type=int, default=None,
                    help='覆盖点组 flag（缺省沿用模板首点 flag）')
    ap.add_argument('--report', default=None, help='写出逐区域 JSON 报告')
    ap.add_argument('--quiet', action='store_true')
    a = ap.parse_args(argv)

    meta = load_template(a.template, a.template_fill_class, a.template_elem)
    regions = rg.load_regions(a.svg, a.regions)
    # 全量可编辑：填充与线迹分区都写成对象；--no-strokes 可退回只写填充。
    fills = [r for r in regions if r.is_fill or a.include_strokes]
    if a.limit:
        fills = fills[:a.limit]
    if not fills:
        raise SystemExit('没有 fill 区域可写')

    # 颜色唯一化（按出现顺序），线程表按此重建
    colors = []
    for r in fills:
        c = r.thread_hex.upper()
        if c not in colors:
            colors.append(c)
    cid_of = {c: i for i, c in enumerate(colors)}

    header, tmeta = rebake_header(meta, colors)

    # 平移：把设计 bbox 中心对到模板对象框中心
    allx = [p[0] for r in fills for p in r.points]
    ally = [p[1] for r in fills for p in r.points]
    dbox = (min(allx) * 10.0, min(ally) * 10.0, max(allx) * 10.0, max(ally) * 10.0)
    if a.offset:
        dx, dy = [float(v) for v in a.offset.split(',')]
        tx, ty = int(round(dx * 10)), int(round(dy * 10))
    elif meta['template_box']:
        b = meta['template_box']
        tx = int(round((b[0] + b[2]) / 2.0 - (dbox[0] + dbox[2]) / 2.0))
        ty = int(round((b[1] + b[3]) / 2.0 - (dbox[1] + dbox[3]) / 2.0))
    else:
        tx = ty = 0

    # 工作单元：--split-subpaths 时 1 简单轮廓 = 1 元素；填充区域若带显著内洞则布尔切分
    work = []
    holes_detected = 0
    holes_split_pieces = 0
    if a.split_subpaths:
        if a.keep_holes:
            subs = load_subpaths(a.svg, keep_holes=True)
            for r in fills:
                for si, contour in enumerate(subs.get(r.region_id) or [r.points]):
                    work.append((r, contour, si))
        else:
            grouped = load_subpaths_grouped(a.svg)
            for r in fills:
                groups = grouped.get(r.region_id) or [(r.points, [])]
                is_filled = r.is_fill or (a.stroke_mode == 'fill')
                si = 0
                for outer, holes in groups:
                    if a.split_holes and is_filled and holes:
                        pieces, n_holes = _split_polygon_with_holes(
                            outer, holes, min_hole_area_mm2=a.min_hole_area
                        )
                        if n_holes > 0:
                            holes_detected += n_holes
                            holes_split_pieces += max(0, len(pieces) - 1)
                    else:
                        pieces = [outer]
                    for piece in pieces:
                        work.append((r, piece, si))
                        si += 1
    else:
        work = [(r, None, 0) for r in fills]

    min_ring_pts = max(4, meta['delta1'] + 2, 0 if meta.get('cnt2_fixed_zero') else meta['delta2'] + 2)
    cleaned_work = []
    for (r, contour, si) in work:
        raw_pts = [(int(round(x * 10)), int(round(y * 10)))
                   for x, y in (contour if contour is not None else r.points)]
        pts = _clean_int_ring(raw_pts, min_ring_pts)
        if not pts:
            continue
        pts = thin(pts, a.max_points)
        pts = _clean_int_ring(pts, min_ring_pts)
        if not pts:
            continue
        cleaned_work.append((r, pts, si))
    if not cleaned_work:
        raise SystemExit('清理退化轮廓后没有可写区域')
    work = cleaned_work

    route_stats = None
    if a.route_optimize:
        work, route_stats = _optimize_routing(work)

    out = bytearray(header)
    out += struct.pack('<H', len(work))
    ns, cids, per_region = [], [], []
    for i, (r, pts, si) in enumerate(work):
        density = int(round(10.0 / r.density_mm)) if r.density_mm > 0 else 45
        angle = int(round(r.angle_deg)) % 360
        cid = cid_of[r.thread_hex.upper()]
        is_stroke = not r.is_fill
        outline = is_stroke and a.stroke_mode == 'outline'
        if is_stroke and a.stroke_mode == 'centerline':
            # 细条带的两条边交替出现，隔点取样近似中心线；按开放折线跑针。
            pts = pts[::2] if len(pts) >= 6 else pts
            outline = True
        if is_stroke and not outline:
            density = max(1, int(round(density * a.stroke_density_scale)))
        # 窄条带作为区域填充时关闭底衬（+0x072=0），保持全部在区域缝制面板可调且不叠厚
        use_underlay = False if (is_stroke and not outline) else None
        el, box = build_element(i == 0, meta, pts, cid, density, angle,
                                (tx, ty), a.place,
                                a.close_point or outline,
                                a.template_fill_class, point_flag=a.point_flag,
                                stroke=outline, underlay=use_underlay)
        out += el
        # 体长公式自洽（体 = 0x142 + 2 + 14n）
        npts = len(pts) + (1 if (a.close_point or outline) else 0)
        want = 0x144 + GROUP_LEN * npts   # 0x142 头 + u16 n
        got = len(el) - (6 + len(a.template_fill_class) if i == 0 else 2)
        if got != want:
            raise SystemExit('元素 %d 体长 %d != 公式 %d' % (i, got, want))
        ns.append(npts)
        cids.append(cid)
        per_region.append(dict(i=i, region_id=r.region_id, subpath=si, role=r.role,
                               color=r.thread_hex, thread=cid, n=npts,
                               density_field=density, angle_field=angle,
                               bbox_design=list(box)))
    out += build_tail(len(work))
    pec_off = len(out)
    out += meta['pec']
    struct.pack_into('<I', out, 8, pec_off)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_bytes(bytes(out))

    ok, rep = selfcheck(a.out, ns, colors, cids, meta, a.template_fill_class)

    if not a.quiet:
        print('模板      : %s  (元素 #%d, %s, delta=%d/%d)'
              % (Path(a.template).name, meta['index'], meta['why'],
                 meta['delta1'], meta['delta2']))
        print('模板判据  : flags=%s  closure=%.3f  rect1=%s margin=%s aff=%s'
              % (meta['point_flags'][:3], meta['closure'],
                 list(struct.unpack_from('<4h', meta['attr'], 0)), meta['margin'],
                 tuple(round(v, 2) for v in meta['aff'])))
        print('源 SVG    : %s' % a.svg)
        print('区域      : %d fill / %d 总数（角色 %s） -> 元素 %d（%s, stroke=%s）'
              % (len(fills), len(regions), dict(Counter(r.role for r in regions)),
                 len(work), '每子路径一个' if a.split_subpaths else '每区域一个', a.stroke_mode))
        if holes_detected:
            print('内洞切分  : %d 个显著内洞（>= %.2f mm²）-> 新增 %d 片无洞多边形'
                  % (holes_detected, a.min_hole_area, holes_split_pieces))
        if route_stats:
            print('走线优化  : 跳针距离 %.1f -> %.1f mm，换色 %d -> %d 次'
                  % (route_stats['travel_before_mm'], route_stats['travel_after_mm'],
                     route_stats['switches_before'], route_stats['switches_after']))
        print('颜色      : %d 种 %s' % (len(colors), colors))
        print('平移      : (%d, %d) 0.1mm = (%.1f, %.1f) mm' % (tx, ty, tx / 10.0, ty / 10.0))
        print('输出      : %s  (%d B, count=%d, PEC=0x%X)'
              % (a.out, len(out), len(work), pec_off))
        print('点数      : min %d / max %d / sum %d' % (min(ns), max(ns), sum(ns)))
        print('')
        print('  #   region_id                  role            color    thr  n    bbox (mm)')
        for row in per_region[:12]:
            b = row['bbox_design']
            print('  %-3d %-27s %-15s %-8s %-4d %-4d %.1f..%.1f x %.1f..%.1f'
                  % (row['i'], row['region_id'][:27], row['role'], row['color'],
                     row['thread'], row['n'], b[0] / 10.0, b[2] / 10.0,
                     b[1] / 10.0, b[3] / 10.0))
        if len(per_region) > 12:
            print('  ... 共 %d 个区域' % len(per_region))
        print('')
        print('自检:')
        for line in rep:
            print(line)
    print('SELFCHECK %s  (count=%d elems=%d points=%d)'
          % ('PASS' if ok else 'FAIL', len(work), len(work), sum(ns)))

    if a.report:
        Path(a.report).write_text(json.dumps(dict(
            template=dict(path=str(a.template), index=meta['index'], why=meta['why'],
                          n=meta['n'], delta=[meta['delta1'], meta['delta2']],
                          margin=list(meta['margin']), aff=list(meta['aff']),
                          box=meta['template_box'], flags=meta['point_flags'][:1]),
            svg=str(a.svg), out=str(a.out), count=len(work), regions_fill=len(fills),
            stroke_mode=a.stroke_mode, holes_detected=holes_detected,
            holes_split_pieces=holes_split_pieces, route_stats=route_stats,
            offset=[tx, ty], colors=colors, regions=per_region,
            points=ns, out_bytes=len(out), pec_off=pec_off), indent=1),
            encoding='utf-8')
        print('report    : %s' % a.report)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
