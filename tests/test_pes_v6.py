"""PES v6 conversion keeps the stitches and the hybrid payload intact."""

from __future__ import annotations

import gzip
import struct
import sys
import zlib
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "hybrid-pipeline"))

import pyembroidery as pe  # noqa: E402

import pes_v6  # noqa: E402
from scripts.audit_pes_pe_design import audit  # noqa: E402


def make_v1(tmp_path: Path) -> Path:
    pattern = pe.EmbPattern()
    pattern.add_thread(pe.EmbThread([0, 0, 0]))
    pattern.stitch_abs(0, 0)
    for i in range(20):
        pattern.stitch_abs(i * 10, (i % 5) * 10)
    pattern.color_change()
    pattern.add_thread(pe.EmbThread([208, 166, 96]))
    for i in range(20):
        pattern.stitch_abs(200 + i * 10, (i % 5) * 10)
    path = tmp_path / "probe.pes"
    pe.write(pattern, str(path), settings={"version": 1, "truncated": False})
    assert path.read_bytes()[:8] == b"#PES0001"
    return path


def attach_svg(path: Path, svg: str) -> None:
    payload = gzip.compress(svg.encode("utf-8"))
    trailer = struct.pack("<II", len(payload), zlib.crc32(payload) & 0xFFFFFFFF) + b"ZZSVG001"
    path.write_bytes(path.read_bytes() + payload + trailer)


def test_convert_reaches_v6_and_keeps_stitches(tmp_path: Path) -> None:
    src = make_v1(tmp_path)
    before = pe.read(str(src))
    dst = tmp_path / "out.pes"
    report = pes_v6.convert(src, dst)

    assert report["out_version"] == "#PES0060"
    after = pe.read(str(dst))
    assert len(after.stitches) == len(before.stitches)
    assert len(after.threadlist) == len(before.threadlist)
    assert dst.read_bytes()[:8] == b"#PES0060"


def test_convert_keeps_the_embedded_svg(tmp_path: Path) -> None:
    src = make_v1(tmp_path)
    svg = '<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm"><path d="M0 0L1 1"/></svg>'
    attach_svg(src, svg)

    dst = tmp_path / "out.pes"
    report = pes_v6.convert(src, dst)
    assert report["trailer_bytes"] > 0

    data = dst.read_bytes()
    assert data[-8:] == b"ZZSVG001"
    length, crc = struct.unpack("<II", data[-16:-8])
    payload = data[-16 - length:-16]
    assert zlib.crc32(payload) & 0xFFFFFFFF == crc
    assert gzip.decompress(payload).decode() == svg


def test_converted_file_passes_the_pe_design_audit(tmp_path: Path) -> None:
    src = make_v1(tmp_path)
    dst = tmp_path / "out.pes"
    pes_v6.convert(src, dst)
    report = audit(dst)
    assert report["passed"], report["errors"]
    assert report["metrics"]["header"] == "#PES0060"
    assert report["metrics"]["stitch_blocks"] >= 1
    assert report["metrics"]["stitches"] > 0
    assert "object_count" not in report["metrics"]


def test_split_trailer_handles_corrupt_gzip_without_crashing() -> None:
    bad_payload = b"not-a-valid-gzip-stream"
    trailer = struct.pack("<II", len(bad_payload), zlib.crc32(bad_payload) & 0xFFFFFFFF) + b"ZZSVG001"
    raw = b"#PES0001" + b"\x00" * 32 + bad_payload + trailer
    bare, found = pes_v6.split_trailer(raw)
    assert bare == raw
    assert found == b""


def test_audit_respects_max_blocks_threshold(tmp_path: Path) -> None:
    src = make_v1(tmp_path)
    dst = tmp_path / "out.pes"
    pes_v6.convert(src, dst)
    report = audit(dst, max_blocks=1)
    assert any("above the 1 budget" in w for w in report["warnings"])
