"""Re-encode a PES v1 file as PES v6, keeping the embedded editable SVG.

    python pes_v6.py design.pes [--out design-v6.pes] [--drop-svg]

Why v6: PE-DESIGN NEXT greys out the stitch-level commands (split / divide by
colour / convert to block) for v1 imports, and enables them once the design is a
v6 object (it carries the node tree after the sew segments). Verified 2026-12-13
against PE-DESIGN NEXT 9.13: a v6 conversion of the same stitches enables the
editing commands, the v1 file does not.

The hybrid payload (gzip SVG + "ZZSVG001" footer) is copied to the end of the new
file unchanged - the trailer is simply appended after the PEC section, which
PE-DESIGN ignores.
"""

from __future__ import annotations

import gzip
import struct
import sys
import tempfile
import zlib
from pathlib import Path

try:
    import pyembroidery as pe
except ImportError:  # pragma: no cover
    raise SystemExit("pyembroidery is required: pip install pyembroidery")


MAGIC = b"ZZSVG001"


def split_trailer(data: bytes) -> tuple[bytes, bytes]:
    """Return (file_without_trailer, trailer_bytes)."""
    at = data.rfind(MAGIC)
    if at < 0 or at + len(MAGIC) != len(data):
        return data, b""
    start = at - 8
    if start < 0:
        return data, b""
    length, crc = struct.unpack("<II", data[start:start + 8])
    begin = start - length
    if begin < 0:
        return data, b""
    payload = data[begin:start]
    if (zlib.crc32(payload) & 0xFFFFFFFF) != crc:
        return data, b""
    try:
        unpacked = gzip.decompress(payload)
    except (OSError, EOFError, zlib.error):
        return data, b""
    if not unpacked.lstrip().startswith(b"<"):
        return data, b""
    return data[:begin], bytes(data[begin:])


def convert(src: Path, dst: Path, drop_svg: bool = False) -> dict:
    raw = src.read_bytes()
    bare, trailer = (raw, b"") if drop_svg else split_trailer(raw)

    if trailer:
        with tempfile.NamedTemporaryFile(suffix=".pes", delete=False) as tmp:
            tmp.write(bare)
            tmp_path = Path(tmp.name)
        try:
            pattern = pe.read(str(tmp_path))
        finally:
            tmp_path.unlink(missing_ok=True)
    else:
        pattern = pe.read(str(src))
    pattern.metadata("name", dst.stem.upper()[:8])
    pe.write(pattern, str(dst), settings={"version": 6, "truncated": False})

    data = dst.read_bytes()
    if trailer:
        dst.write_bytes(data + trailer)
        data = dst.read_bytes()

    report = {
        "in": str(src),
        "out": str(dst),
        "src_version": raw[:8].decode("ascii", "replace"),
        "out_version": data[:8].decode("ascii", "replace"),
        "stitches": len(pattern.stitches),
        "threads": len(pattern.threadlist),
        "trailer_bytes": len(trailer),
        "out_size": len(data),
    }
    return report


def main() -> int:
    args = [a for a in sys.argv[1:]]
    if not args:
        print(__doc__)
        return 2
    drop = "--drop-svg" in args
    args = [a for a in args if a != "--drop-svg"]
    out = None
    if "--out" in args:
        i = args.index("--out")
        out = Path(args[i + 1])
        del args[i:i + 2]
    src = Path(args[0])
    dst = out or src.with_name(src.stem + "-v6.pes")
    report = convert(src, dst, drop_svg=drop)
    for k, v in report.items():
        print(f"{k}: {v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
