"""Hybrid PES bridge.

The binary container work lives in the Rust workspace under rust/ (crates pes-core,
hybrid, audit, cli). This module is the thin Python edge: it shells out to the
pet-embroidery CLI so the service, tests and CI all use one implementation.

Set PET_EMBROIDERY_BIN to override the binary location.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_BIN = BASE_DIR / "rust" / "target" / "release" / "pet-embroidery"
MAGIC = b"ZZSVG001"
FOOTER_LEN = 16


class HybridPesError(RuntimeError):
    """Raised when the Rust helper is missing or the container is invalid."""


def binary_path() -> Path | None:
    override = os.environ.get("PET_EMBROIDERY_BIN", "").strip()
    if not override:
        try:
            from app.config import get_settings

            override = (get_settings().pet_embroidery_bin or "").strip()
        except Exception:  # noqa: BLE001
            override = ""
    if override:
        path = Path(override)
        return path if path.exists() else None
    if DEFAULT_BIN.exists():
        return DEFAULT_BIN
    found = shutil.which("pet-embroidery")
    return Path(found) if found else None


def is_available() -> bool:
    return binary_path() is not None


def _run(args: list[str], *, timeout: float = 120.0) -> subprocess.CompletedProcess[str]:
    binary = binary_path()
    if binary is None:
        raise HybridPesError(
            "pet-embroidery binary not found; build it with: cd rust && cargo build --release"
        )
    return subprocess.run(
        [str(binary), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def has_payload(pes_bytes: bytes) -> bool:
    """Cheap structural check: trailer or gap footer carrying the ZZSVG001 magic."""

    if len(pes_bytes) < 12 + FOOTER_LEN:
        return False
    if pes_bytes[-8:] == MAGIC:
        return True
    pec_offset = int.from_bytes(pes_bytes[8:12], "little")
    if FOOTER_LEN <= pec_offset <= len(pes_bytes):
        start = pec_offset - FOOTER_LEN
        return pes_bytes[start + 8 : start + 16] == MAGIC
    return False


def pack(raw_pes: bytes, svg_text: str, mode: str = "trailer") -> bytes:
    """Wrap a standard PES byte stream with the editable SVG payload."""

    with tempfile.TemporaryDirectory(prefix="hybrid-pes-") as tmp:
        raw_path = Path(tmp) / "raw.pes"
        svg_path = Path(tmp) / "design.svg"
        out_path = Path(tmp) / "out.pes"
        raw_path.write_bytes(raw_pes)
        svg_path.write_text(svg_text, encoding="utf-8")
        result = _run(["pack", "--pes", str(raw_path), "--svg", str(svg_path), "-o", str(out_path), "--mode", mode])
        if result.returncode != 0 or not out_path.exists():
            raise HybridPesError(result.stderr.strip() or "pack failed")
        return out_path.read_bytes()


def unpack(pes_bytes: bytes) -> str:
    """Return the embedded editable SVG."""

    with tempfile.TemporaryDirectory(prefix="hybrid-pes-") as tmp:
        pes_path = Path(tmp) / "design.pes"
        pes_path.write_bytes(pes_bytes)
        result = _run(["unpack", str(pes_path)])
        if result.returncode != 0:
            raise HybridPesError(result.stderr.strip() or "unpack failed")
        return result.stdout


def verify(pes_bytes: bytes) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="hybrid-pes-") as tmp:
        pes_path = Path(tmp) / "design.pes"
        pes_path.write_bytes(pes_bytes)
        result = _run(["verify", str(pes_path)])
        try:
            return json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise HybridPesError(result.stderr.strip() or "verify returned invalid JSON") from exc


def info(pes_bytes: bytes) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="hybrid-pes-") as tmp:
        pes_path = Path(tmp) / "design.pes"
        pes_path.write_bytes(pes_bytes)
        result = _run(["info", str(pes_path)])
        if result.returncode != 0:
            raise HybridPesError(result.stderr.strip() or "info failed")
        return json.loads(result.stdout)


def audit(pes_bytes: bytes, hoop_mm: tuple[float, float] = (130.0, 180.0)) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="hybrid-pes-") as tmp:
        pes_path = Path(tmp) / "design.pes"
        pes_path.write_bytes(pes_bytes)
        result = _run(
            ["audit", str(pes_path), "--hoop", f"{hoop_mm[0]:g}x{hoop_mm[1]:g}", "--json"],
            timeout=180.0,
        )
        try:
            return json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise HybridPesError(result.stderr.strip() or "audit returned invalid JSON") from exc


def audit_report(pes_bytes: bytes, hoop_mm: tuple[float, float] = (130.0, 180.0)) -> dict[str, Any]:
    """Compact report for MCP responses."""

    report = audit(pes_bytes, hoop_mm)
    gates = [
        {
            "id": gate.get("id"),
            "name": gate.get("name"),
            "passed": gate.get("passed"),
            "errors": gate.get("errors", []),
            "warnings": gate.get("warnings", []),
        }
        for gate in report.get("gates", [])
    ]
    structure = info(pes_bytes)
    magic = str(structure.get("magic") or "")
    version_num = structure.get("version")
    if magic == "#PES0060" or version_num == 60:
        ver_tag = "v6"
    elif magic == "#PES0090" or version_num == 90:
        ver_tag = "v9"
    elif magic == "#PES0001" or version_num == 1:
        ver_tag = "v1"
    elif version_num:
        ver_tag = f"v{version_num}"
    else:
        ver_tag = "v1"
    embedded = has_payload(pes_bytes)
    has_cemb = bool(structure.get("has_cemb_one"))
    has_csew = bool(structure.get("has_csew_seg"))
    # Native #PES0090 object containers legitimately omit CEmbOne/CSewSeg,
    # whereas v1/v6 require both blocks (and v9 must pair CSewSeg with CEmbOne).
    if magic == "#PES0090":
        pe_compat = (not has_csew) or has_cemb
    else:
        pe_compat = has_cemb and has_csew
    return {
        "passed": bool(report.get("passed")),
        "gates": gates,
        "structure": structure,
        "pes_format": f"hybrid_{ver_tag}" if embedded else f"pes_{ver_tag}",
        "pe_design_compat": pe_compat,
        "zigzag_editable": embedded,
    }
