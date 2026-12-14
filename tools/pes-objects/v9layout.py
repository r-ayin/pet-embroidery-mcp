"""Shared PES v9 layout helpers.

Two things every tool needs and nobody should re-implement:

  * reading the thread table, whose absolute offset depends on how the header was
    cloned (official sample vs PE-DESIGN tutorial clone). The invariant that always
    holds is: the thread table ends exactly where the object-count u16 begins, which
    is two bytes before the first object element.
  * decoding one thread record (catalog number, RGB, name, type).

`parse_v9_header` in re7/graft_pec.py reads the official layout; for tutorial-cloned
headers it reports thread_count = 0. Use locate_thread_table() instead when the file
may come from either writer.
"""

from __future__ import annotations

import struct


def u16(d, o):
    return struct.unpack_from("<H", d, o)[0]


def u32(d, o):
    return struct.unpack_from("<I", d, o)[0]


def cstr(d, p, limit):
    """Read a u8-length-prefixed string; returns (bytes | None, next_offset)."""
    if p >= limit:
        return None, p
    n = d[p]
    if p + 1 + n > limit:
        return None, p
    return bytes(d[p + 1:p + 1 + n]), p + 1 + n


def thread_record(d, p, limit):
    """Parse one v9 thread record, or None when the bytes are not one.

    record = u8 len + catalog(digits) + rgb u8x3 + 00 + 0A 00 00 00
             + u8 len + name + u8 len + "EMBROIDERY" + u8 0
    """
    cat, q = cstr(d, p, limit)
    if cat is None or not (1 <= len(cat) <= 6) or not all(48 <= c <= 57 for c in cat):
        return None
    if q + 4 > limit:
        return None
    rgb = bytes(d[q:q + 3])
    q += 3
    if d[q] != 0:
        return None
    q += 1
    if bytes(d[q:q + 4]) != b"\x0a\x00\x00\x00":
        return None
    q += 4
    name, q = cstr(d, q, limit)
    typ, q = cstr(d, q, limit)
    empty, q = cstr(d, q, limit)
    if typ != b"EMBROIDERY" or empty != b"" or name is None:
        return None
    return dict(start=p, end=q, catalog=cat, rgb=rgb, name=name)


def locate_thread_table(d, stop, lo=0x40, hi=0x2000):
    """Find the thread table that ends exactly at `stop` (the object-count u16).

    Returns dict(count_off, count, recs, end) or None.
    """
    hi = min(hi, stop, len(d) - 1)
    for off in range(lo, hi - 1):
        cnt = u16(d, off)
        if not (1 <= cnt <= 64):
            continue
        p = off + 2
        recs = []
        ok = True
        for _ in range(cnt):
            r = thread_record(d, p, min(len(d), stop + 0x1000))
            if r is None:
                ok = False
                break
            recs.append(r)
            p = r["end"]
        if ok and p == stop:
            return dict(count_off=off, count=cnt, recs=recs, end=p)
    return None


def thread_colours(d, stop):
    """Colour list for a v9 file, tolerant of either header layout."""
    table = locate_thread_table(d, stop)
    if table is None:
        return []
    return [dict(hex="#%s" % r["rgb"].hex().upper(), catalog=r["catalog"].decode("ascii"),
                 name=r["name"].decode("latin-1")) for r in table["recs"]]