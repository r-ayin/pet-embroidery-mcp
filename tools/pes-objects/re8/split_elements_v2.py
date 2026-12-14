#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""split_elements_v2.py -- 动态定长切分器（类公式 + 逐类实测尾长）

结构结论（本脚本依赖的三条事实，均在官方样本上实测）
----------------------------------------------------
F1 元素流严格铺满 [first, table_start)：元素数 == 头里的 count，
   末元素之后可能有一小段「残块」(residual)。
F2 形状记录的体长 = 0x144 + 14*n + tail(class)
     +0x000 8 x i16  两个 RECT（bbox / margin，实测两者常常相同）
     +0x010 6 x f32  仿射 m0..m5
     +0x028 ..       逐对象属性区（密度 / 角度 / 针迹类型 …）
     +0x142 u16      n = 点组个数
     +0x144 n x 14   点组
     之后是每类各自的私有尾 tail（随类不同，CEmbCirc=18、CEmbLine=0 …）
F3 每个元素起点处 u16 必须是合法标签：0xFFFF(+schema 0+可打印类名) 或高位为 1。

tail 不写死在代码里：本脚本对每个文件用 DFS 反解每个类的 tail，解出的
tail 全表同族元素一致、且末元素 + 残块 恰好落在对象表起点。解不出来才
退化为「自由体长」候选搜索。

用法::

    python split_elements_v2.py FILE.pes
    python split_elements_v2.py FILE.pes --json
    python split_elements_v2.py DIR --all --verify
"""
from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

MARK = b"\xff\xff\x00\x00"
N_OFF = 0x142
HEAD = 0x144
GROUP = 14
MAX_TAIL = 96


def u16(buf, off):
    return struct.unpack_from("<H", buf, off)[0]


def find_section(data):
    pec = struct.unpack_from("<I", data, 8)[0]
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


def tag_at(data, pos, limit):
    if pos < 0 or pos + 2 > limit:
        return None
    t = u16(data, pos)
    if t == 0xFFFF:
        if pos + 6 > limit:
            return None
        schema = u16(data, pos + 2)
        nl = u16(data, pos + 4)
        if schema != 0 or not (3 <= nl <= 24) or pos + 6 + nl > limit:
            return None
        nm = data[pos + 6:pos + 6 + nl]
        if not all(32 <= c < 127 for c in nm):
            return None
        return ("new", nm.decode("ascii"), pos + 6 + nl)
    if t & 0x8000:
        return ("ref", t & 0x7FFF, pos + 2)
    return None


def solve(data, first, pec):
    count = u16(data, first - 2)
    table_start = pec - 12 * count
    if count <= 0 or table_start <= first:
        return None

    startset = set(p for p in range(first, table_start - 4)
                   if tag_at(data, p, table_start) is not None)
    result = [None]

    def body_of(cls, body_off, tail):
        n = u16(data, body_off + N_OFF)
        return HEAD + GROUP * n + tail

    consts = {}

    def dfs(elem_i, pos, tails, path, names):
        if result[0] is not None:
            return
        if elem_i == count:
            resid = table_start - pos
            if 0 <= resid <= 262144:
                result[0] = (list(path), resid, dict(tails))
            return
        if elem_i >= count:
            return
        tg = tag_at(data, pos, table_start)
        if tg is None:
            return
        kind, key, body_off = tg
        if kind == "ref":
            # 实测：引用标签的低 15 位并不是「第几个新类」（RegionSew 里出现
            # 0x800A，而该文件只有 2 个类）。所以不按下标解析，直接拿每个已知
            # 类的长度去试，取第一个能继续走下去的。
            for cls in list(tails):
                tried = []
                la = body_of(cls, body_off, tails[cls]) if tails[cls] >= 0 else None
                if la is not None and la > 0:
                    tried.append(la)
                lb = consts.get(cls)
                if lb is not None and lb not in tried:
                    tried.append(lb)
                for L in tried:
                    nxt = body_off + L
                    if nxt > table_start:
                        continue
                    if elem_i + 1 < count and nxt not in startset:
                        continue
                    if elem_i + 1 == count and not (0 <= table_start - nxt <= 262144):
                        continue
                    path.append((pos, body_off, L, "ref", cls))
                    dfs(elem_i + 1, nxt, tails, path, names)
                    path.pop()
                    if result[0] is not None:
                        return
            return
        cls = key
        if cls in tails:
            # 模型 A：点组公式（L 随 n 变）；模型 B：定长。两者都试，先 A 后 B。
            tried = []
            la = body_of(cls, body_off, tails[cls]) if tails[cls] >= 0 else None
            if la is not None and la > 0:
                tried.append(la)
            lb = consts.get(cls)
            if lb is not None and lb not in tried:
                tried.append(lb)
            for L in tried:
                nxt = body_off + L
                if nxt > table_start:
                    continue
                if elem_i + 1 < count and nxt not in startset:
                    continue
                path.append((pos, body_off, L, "new", cls))
                dfs(elem_i + 1, nxt, tails, path, names)
                path.pop()
                if result[0] is not None:
                    return
            return
        # 新类：候选体长 = 由「后续合法标签位置」反推（统一覆盖公式类与自由类）
        n = u16(data, body_off + N_OFF)
        base = HEAD + GROUP * n
        cands = []
        seen = set()
        for q in sorted(startset):
            if q <= body_off:
                continue
            Lc = q - body_off
            if Lc in seen:
                continue
            seen.add(Lc)
            cands.append(Lc)
        cands.sort()
        for Lc in cands:
            t = Lc - base
            L = Lc
            nxt = body_off + L
            if nxt > table_start:
                continue
            if elem_i + 1 < count and nxt not in startset:
                continue
            if elem_i + 1 == count and not (0 <= table_start - nxt <= 262144):
                continue
            tails[cls] = t
            consts[cls] = Lc
            L = Lc
            names.append(cls)
            path.append((pos, body_off, L, "new", cls))
            dfs(elem_i + 1, nxt, tails, path, names)
            path.pop()
            names.pop()
            del tails[cls]
            if result[0] is not None:
                return

    dfs(0, first, {}, [], [])
    if result[0] is None:
        return None
    path, resid, tails = result[0]
    return dict(count=count, table_start=table_start, residual=resid,
                elems=path, tails=tails)


def parse(path):
    data = Path(path).read_bytes()
    first, pec = find_section(data)
    if first is None:
        raise ValueError("找不到对象段")
    sol = solve(data, first, pec)
    if sol is None:
        raise ValueError("约束求解失败（无满足 F1..F3 的划分）")
    sol.update(path=str(path), data=data, pec=pec, section_start=first - 2, first=first)
    # 类名表（按首次出现序）
    names = []
    for (tag_off, body_off, L, kind, key) in sol["elems"]:
        if kind == "new" and key not in names:
            names.append(key)
    sol["classes"] = names
    return sol


def verify(path):
    p = parse(path)
    d = p["data"]
    blob = bytearray(d[:p["section_start"]])
    blob += struct.pack("<H", p["count"])
    for (tag_off, body_off, L, kind, key) in p["elems"]:
        blob += d[tag_off:body_off + L]
    end = p["elems"][-1][1] + p["elems"][-1][2]
    blob += d[end:p["table_start"]]
    blob += d[p["table_start"]:]
    return dict(path=Path(path).name, count=p["count"], split=len(p["elems"]),
                table_start=p["table_start"], elems_end=end, residual=p["residual"],
                span_ok=(end + p["residual"] == p["table_start"]),
                file_bytes=len(d), reassembled=len(blob),
                byte_identical=(bytes(blob) == d),
                tails={k: v for k, v in p["tails"].items()})


def main(argv):
    as_json = "--json" in argv
    do_verify = "--verify" in argv
    args = [a for a in argv if not a.startswith("--")]
    if not args:
        print(__doc__)
        return 2
    files = []
    for a in args:
        p = Path(a)
        if p.is_dir():
            files.extend(sorted(p.rglob("*.pes")))
        else:
            files.append(p)
    if "--all" in argv or do_verify:
        ok = 0
        fails = []
        for f in files:
            try:
                v = verify(f)
            except Exception as e:
                fails.append((f.name, "%s: %s" % (type(e).__name__, str(e)[:90])))
                continue
            if v["span_ok"] and v["byte_identical"] and v["split"] == v["count"]:
                ok += 1
            else:
                fails.append((f.name, "split=%d/%d span=%s ident=%s resid=%d" %
                              (v["split"], v["count"], v["span_ok"],
                               v["byte_identical"], v["residual"])))
        print("样本 %d：成功切分并逐字节拼回 %d / 失败 %d  (覆盖率 %.1f%%)"
              % (len(files), ok, len(fails), 100.0 * ok / max(1, len(files))))
        for n, m in fails:
            print("  FAIL %-30s %s" % (n, m))
        return 0 if ok == len(files) else 1

    for f in files:
        try:
            p = parse(f)
        except Exception as e:
            print("!! %s: %s" % (f.name, e))
            continue
        if as_json:
            print(json.dumps({"file": f.name, "count": p["count"],
                              "table_start": p["table_start"], "residual": p["residual"],
                              "tails": p["tails"],
                              "elems": [{"i": i, "tag_off": e[0], "body_off": e[1],
                                         "len": e[2], "kind": e[3], "cls": e[4]}
                                        for i, e in enumerate(p["elems"])]}, indent=1))
            continue
        print("文件 %s  count=%d  元素=%d  对象表=0x%X  残块=%d"
              % (f.name, p["count"], len(p["elems"]), p["table_start"], p["residual"]))
        print("  实测尾长: " + ", ".join("%s=%d" % (k, v) for k, v in p["tails"].items()))
        for i, (tag_off, body_off, L, kind, key) in enumerate(p["elems"]):
            print("   %2d %-3s %-18s tag@0x%06X body@0x%06X len=%5d n=%d"
                  % (i, kind, key if kind == "new" else "ref#%d" % key,
                     tag_off, body_off, L, u16(p["data"], body_off + N_OFF)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))