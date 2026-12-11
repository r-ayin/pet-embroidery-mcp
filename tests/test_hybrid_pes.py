"""Hybrid PES bridge tests: the Rust CLI is the single implementation."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from app.pipeline import hybrid_pes

pytestmark = pytest.mark.skipif(
    not hybrid_pes.is_available(),
    reason="pet-embroidery Rust binary not built (cd rust && cargo build --release)",
)


def _demo_pes(tmp_path: Path) -> bytes:
    out = tmp_path / "demo.pes"
    binary = hybrid_pes.binary_path()
    assert binary is not None
    result = subprocess.run(
        [str(binary), "demo", "-o", str(out)],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    return out.read_bytes()


def test_demo_container_passes_every_gate(tmp_path: Path) -> None:
    data = _demo_pes(tmp_path)
    report = hybrid_pes.audit_report(data)
    assert report["passed"] is True, report["gates"]
    assert report["pe_design_compat"] is True
    assert report["zigzag_editable"] is True
    assert report["structure"]["magic"] == "#PES0001"


def test_unpack_returns_editable_svg(tmp_path: Path) -> None:
    data = _demo_pes(tmp_path)
    svg = hybrid_pes.unpack(data)
    assert "<svg" in svg
    assert "viewBox" in svg
    assert "mm" in svg


def _strip_trailer(data: bytes) -> bytes:
    """Remove the trailer payload and footer to recover the plain PES container."""

    payload_len = int.from_bytes(data[-16:-12], "little")
    return data[: len(data) - 16 - payload_len]


def test_pack_and_verify_round_trip(tmp_path: Path) -> None:
    data = _demo_pes(tmp_path)
    svg = hybrid_pes.unpack(data)
    plain = _strip_trailer(data)
    assert hybrid_pes.has_payload(plain) is False
    repacked = hybrid_pes.pack(plain, svg, mode="gap")
    assert hybrid_pes.has_payload(repacked)
    assert hybrid_pes.unpack(repacked).strip() == svg.strip()
    report = hybrid_pes.verify(repacked)
    assert report["crc_ok"] is True
    assert report["mode"] == "gap"


def test_plain_pes_is_not_reported_as_hybrid(tmp_path: Path) -> None:
    plain = _strip_trailer(_demo_pes(tmp_path))
    assert hybrid_pes.has_payload(plain) is False


def test_corrupted_payload_fails_verification(tmp_path: Path) -> None:
    data = bytearray(_demo_pes(tmp_path))
    data[-1] ^= 0xFF
    report = hybrid_pes.verify(bytes(data))
    assert report["crc_ok"] is False
