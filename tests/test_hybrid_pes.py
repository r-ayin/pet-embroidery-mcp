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
    # Flip a byte inside the compressed payload (before the 16-byte footer)
    # so the ZZSVG001 magic stays intact and CRC32 mismatch is reported.
    data[-hybrid_pes.FOOTER_LEN - 1] ^= 0xFF
    report = hybrid_pes.verify(bytes(data))
    assert report["has_payload"] is True
    assert report["crc_ok"] is False

    # Corrupting the magic itself also fails verification cleanly.
    magic_broken = bytearray(_demo_pes(tmp_path))
    magic_broken[-1] ^= 0xFF
    report_magic = hybrid_pes.verify(bytes(magic_broken))
    assert report_magic["has_payload"] is False
    assert report_magic["crc_ok"] is False


def test_stage3_digitize_emits_hybrid_pes_v6_passing_both_audits(tmp_path: Path) -> None:
    from PIL import Image, ImageDraw

    from app.config import Settings
    from app.models import ProjectConfig
    from app.pipeline import stage2_quantize, stage3_digitize
    from scripts.audit_pes_pe_design import audit as pe_design_audit

    # Build a clean 2-colour artwork on white background and run Stage 2 -> Stage 3.
    img = Image.new("RGB", (320, 320), "#FFFFFF")
    draw = ImageDraw.Draw(img)
    draw.ellipse([48, 48, 272, 272], fill="#E08A3C", outline="#282828", width=16)
    src_png = tmp_path / "src.png"
    img.save(src_png)

    cfg = ProjectConfig(
        max_colors=3,
        width_mm=70.0,
        hoop_size_mm="130x180",
        output_format="pes",
        outline_mode="triple_run",
    )
    clean_png = tmp_path / "stage2_clean.png"
    q = stage2_quantize.quantize_image(
        source_path=src_png,
        output_path=clean_png,
        config=cfg,
        working_size=320,
    )
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        lk888_api_key="test-key",
        allow_fallback_digitizer=True,
        zigzag_bin="nonexistent-zigzag-bin",
    )
    result = stage3_digitize.digitize(
        clean_png=clean_png,
        output_dir=tmp_path / "out",
        config=cfg,
        settings=settings,
        palette=q.colors,
        formats=["pes"],
        project_id="test_proj",
        revision_id="rev_1",
        engine_preference="engineered-pyembroidery",
    )

    pes_path = result.stitch_paths["pes"]
    pes_bytes = pes_path.read_bytes()
    assert pes_bytes[:8] == b"#PES0060"
    assert result.stats.get("hybrid_pes") is True
    assert hybrid_pes.has_payload(pes_bytes) is True

    # Must pass all Rust gates (Gate 1/2/3/5) with zero Gate 1 warnings.
    rust_report = hybrid_pes.audit_report(pes_bytes, hoop_mm=(130.0, 180.0))
    assert rust_report["passed"] is True, rust_report["gates"]
    assert rust_report["pes_format"] == "hybrid_v6"
    gate1 = next(g for g in rust_report["gates"] if g["id"] == "gate1")
    assert gate1["warnings"] == []

    # Must also pass PE-Design byte + stitch audit cleanly.
    pe_report = pe_design_audit(pes_path)
    assert pe_report["passed"] is True, pe_report["errors"]
    assert pe_report["metrics"]["header"] == "#PES0060"
    assert "object_count" not in pe_report["metrics"]
