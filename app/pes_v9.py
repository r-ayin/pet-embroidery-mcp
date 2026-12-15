"""Rewrite a stitch-level PES as a PE-DESIGN v9 file with editable object records.

PE-DESIGN shows a design as parametric objects only when the container carries
object records (see tools/pes-objects/README.md). The digitizer writes plain v1/v6
stitch files (with an optional ZZSVG001 editable SVG trailer), so every .pes we
hand out is upgraded here: the stitches of the same design are re-emitted as
CEmbLine object elements, the real PEC is grafted back so the file sews exactly
what it showed, and any editable SVG trailer is preserved so both PE-DESIGN and
patched ZigZag can open the same file.

Conversion needs a PE-DESIGN v9 sample as the header template (auto-discovered
from local data/templates/ or an installed PE-DESIGN, or configured via
V9_TEMPLATE in .env / environment). Without one the file is left untouched - a
stitch-level PES v6 (+ SVG trailer) is still valid, just not editable as shapes
inside PE-DESIGN.
"""

from __future__ import annotations

import gzip
import logging
import os
import re
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[1]
OBJ = ROOT / "tools" / "pes-objects"
HYBRID_MAGIC = b"ZZSVG001"
HYBRID_FOOTER = 16


def _sample_roots() -> list[Path]:
    """Candidate directories for auto-discovering a licensed PE-DESIGN v9 sample."""

    roots: list[Path] = [ROOT / "data" / "templates"]
    for drive in ("c", "d", "e"):
        for base in (f"/mnt/{drive}", f"{drive.upper()}:"):
            roots.extend(
                [
                    Path(f"{base}/Program Files (x86)/Common Files/BIL/PE-DESIGN NEXT/Sample"),
                    Path(f"{base}/Program Files/Common Files/BIL/PE-DESIGN NEXT/Sample"),
                    Path(f"{base}/Program Files (x86)/Common Files/BIL/PE-DESIGN 10/Sample"),
                    Path(f"{base}/Program Files (x86)/Common Files/BIL/PE-DESIGN 11/Sample"),
                    Path(f"{base}/PE-DESIGN-CN/Common Files/BIL/PE-DESIGN NEXT/Sample"),
                    Path(f"{base}/PE-DESIGN-CN/program files/Brother/PE-DESIGN NEXT/Sample"),
                ]
            )
    return roots


SAMPLES = _sample_roots()
PREFERRED = "StemAndCandlewick_Sample.pes"
_discovered: dict[str, Path | None] = {}


def looks_like_v9(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return fh.read(8) == b"#PES0090"
    except OSError:
        return False


def _extract_embedded_svg(path: Path) -> str | None:
    """Extract an existing ZZSVG001 trailer SVG without requiring the Rust binary."""

    try:
        data = path.read_bytes()
    except OSError:
        return None
    if len(data) < 12 + HYBRID_FOOTER or data[-8:] != HYBRID_MAGIC:
        return None
    length, crc = struct.unpack("<II", data[-HYBRID_FOOTER:-8])
    begin = len(data) - HYBRID_FOOTER - length
    if length == 0 or begin < 12:
        return None
    payload = data[begin : len(data) - HYBRID_FOOTER]
    if (zlib.crc32(payload) & 0xFFFFFFFF) != crc:
        return None
    try:
        return gzip.decompress(payload).decode("utf-8")
    except (OSError, EOFError, zlib.error, UnicodeDecodeError):
        return None


def discover_template(*, refresh: bool = False) -> Path | None:
    """Find a v9 sample from data/templates or an installed PE-DESIGN."""

    if not refresh and "path" in _discovered:
        cached = _discovered["path"]
        if cached is None or cached.exists():
            return cached
    found: Path | None = None
    for root in _sample_roots():
        if not root.is_dir():
            continue
        preferred = list(root.rglob(PREFERRED))
        candidates = [p for p in preferred if looks_like_v9(p)]
        if not candidates:
            candidates = [p for p in sorted(root.rglob("*_Sample.pes")) if looks_like_v9(p)]
        if not candidates and root.name == "templates":
            candidates = [p for p in sorted(root.rglob("*.pes")) if looks_like_v9(p)]
        if candidates:
            found = candidates[0]
            break
    _discovered["path"] = found
    return found


def _settings_override(attr: str) -> Any:
    try:
        from app.config import get_settings

        return getattr(get_settings(), attr, None)
    except Exception:  # noqa: BLE001
        return None


def template_path(settings: Any = None) -> Path | None:
    if "V9_TEMPLATE" in os.environ:
        override = os.environ.get("V9_TEMPLATE", "").strip()
        if override:
            candidate = Path(override)
            return candidate if candidate.exists() else None
        return None
    cfg_val = getattr(settings, "v9_template", None) if settings is not None else _settings_override("v9_template")
    if isinstance(cfg_val, str) and cfg_val.strip():
        candidate = Path(cfg_val.strip())
        return candidate if candidate.exists() else None
    return discover_template()


FILL_SAMPLE = "tutorial_6-autopunch.pes"


def mode(settings: Any = None) -> str:
    if "V9_MODE" in os.environ:
        raw = os.environ.get("V9_MODE", "").strip().lower()
        return "runs" if raw == "runs" else "regions"
    cfg_val = getattr(settings, "v9_mode", None) if settings is not None else _settings_override("v9_mode")
    if isinstance(cfg_val, str) and cfg_val.strip().lower() == "runs":
        return "runs"
    return "regions"


def fill_template_path(settings: Any = None, *, refresh: bool = False) -> Path | None:
    """A sample carrying a closed fill CEmbLine; the region writer needs one."""

    if "V9_FILL_TEMPLATE" in os.environ:
        override = os.environ.get("V9_FILL_TEMPLATE", "").strip()
        if override:
            candidate = Path(override)
            return candidate if candidate.exists() else None
        return None
    cfg_val = (
        getattr(settings, "v9_fill_template", None)
        if settings is not None
        else _settings_override("v9_fill_template")
    )
    if isinstance(cfg_val, str) and cfg_val.strip():
        candidate = Path(cfg_val.strip())
        return candidate if candidate.exists() else None
    if not refresh and "fill" in _discovered:
        cached = _discovered["fill"]
        if cached is None or cached.exists():
            return cached
    found: Path | None = None
    for root in _sample_roots():
        # tutorial samples sit next to the Sample tree, not inside it
        for base in (root, root.parent / "Tutorial"):
            if not base.is_dir():
                continue
            hits = [p for p in sorted(base.rglob(FILL_SAMPLE)) if looks_like_v9(p)]
            if not hits and base.name == "templates":
                hits = [
                    p
                    for p in sorted(base.rglob("*.pes"))
                    if ("autopunch" in p.name.lower() or "fill" in p.name.lower()) and looks_like_v9(p)
                ]
            if hits:
                found = hits[0]
                break
        if found:
            break
    _discovered["fill"] = found
    return found


def enabled(settings: Any = None) -> bool:
    if "PES_OBJECTS" in os.environ:
        return os.environ.get("PES_OBJECTS", "1").lower() not in {"0", "off", "false"}
    cfg_val = getattr(settings, "pes_objects", None) if settings is not None else _settings_override("pes_objects")
    if isinstance(cfg_val, bool):
        return cfg_val
    return True


def tools_present() -> bool:
    has_graft = (OBJ / "re7" / "graft_pec.py").is_file()
    has_builder = (OBJ / "re9" / "build_v9_regions.py").is_file() or (OBJ / "re6" / "build_v9_runs.py").is_file()
    return has_graft and has_builder


def status(settings: Any = None) -> dict[str, Any]:
    """Live diagnostic snapshot for /health and get_embroidery_setup_guide."""

    is_enabled = enabled(settings)
    has_tools = tools_present()
    pref_mode = mode(settings)
    tpl = template_path(settings) if is_enabled else None
    fill_tpl = fill_template_path(settings) if is_enabled else None
    can_regions = bool(
        is_enabled
        and has_tools
        and pref_mode != "runs"
        and fill_tpl is not None
        and (OBJ / "re9" / "build_v9_regions.py").is_file()
    )
    can_runs = bool(
        is_enabled
        and has_tools
        and tpl is not None
        and (OBJ / "re6" / "build_v9_runs.py").is_file()
    )
    effective_mode = "regions" if can_regions else ("runs" if can_runs else "none")
    ready = effective_mode != "none"
    if not is_enabled:
        reason = "disabled via PES_OBJECTS=0"
    elif not has_tools:
        reason = "tools/pes-objects scripts missing from installation"
    elif not ready:
        reason = (
            "no #PES0090 PE-DESIGN sample found; set V9_FILL_TEMPLATE / V9_TEMPLATE in .env "
            "or copy licensed tutorial_6-autopunch.pes / StemAndCandlewick_Sample.pes into data/templates/"
        )
    else:
        reason = f"ready ({effective_mode} mode)"
    return {
        "enabled": is_enabled,
        "tools_present": has_tools,
        "preferred_mode": pref_mode,
        "effective_mode": effective_mode,
        "template_found": tpl is not None,
        "template_name": tpl.name if tpl is not None else None,
        "fill_template_found": fill_tpl is not None,
        "fill_template_name": fill_tpl.name if fill_tpl is not None else None,
        "ready": ready,
        "reason": reason,
    }


def _run(cmd: list[str], timeout: int = 900) -> tuple[bool, str]:
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    if done.returncode != 0:
        return False, (done.stderr or done.stdout or "").strip()[-800:]
    return True, done.stdout.strip()[-800:]


_NEGATED_OUTLINE_RE = re.compile(
    r"(?:无|不要|不加|不用|去掉|去除|取消|免|没有)\s*(?:任何|黑色|深色|粗|细)?\s*"
    r"(?:勾边|描边|轮廓线?|外轮廓|边框|锁边|包边|跑针|线稿)"
    r"|\b(?:no|without|zero)\s+(?:dark\s+|black\s+|thick\s+|thin\s+)?(?:outlines?|contours?|borders?|line\s*-?\s*art)\b"
    r"|\boutline\s*-\s*free\b",
    re.IGNORECASE,
)

_POSITIVE_OUTLINE_RE = re.compile(
    r"(?:勾边|描边|轮廓线|外轮廓|锁边|包边|跑针|平针|三倍重针|线稿|红线绣|素描线|单线绣)"
    r"|\b(?:outline|outlines|outlined|contour\s+line|line\s*-?\s*art|lineart|running\s+stitch|triple\s+run|satin\s+border|redwork|sketch\s+line)\b",
    re.IGNORECASE,
)


def prompt_requests_outline(
    custom_prompt: str = "",
    prompt_delta: str = "",
    *,
    style_preset: str | None = None,
    stitch_style: str | None = None,
) -> bool:
    """Return True only when the user explicitly asked for outlines/lineart.

    By default every PE-DESIGN v9 object is emitted as a Region Fill (+0x02A=0,
    +0x066=1) so users edit all stitches uniformly in the Region Sew panel.
    Negated instructions like '无勾边' or 'outline-free' never trigger outline mode.
    """

    if (style_preset or "").strip().lower() == "minimal_lineart":
        return True
    if (stitch_style or "").strip().lower() == "contour":
        return True
    combined = " ".join(part.strip() for part in (custom_prompt or "", prompt_delta or "") if part and part.strip())
    if not combined:
        return False
    scrubbed = _NEGATED_OUTLINE_RE.sub(" ", combined)
    return bool(_POSITIVE_OUTLINE_RE.search(scrubbed))


def resolve_stroke_mode(config: Any = None, *, stroke_mode: str | None = None) -> str:
    """Resolve v9 build_v9_regions --stroke-mode: default 'fill', 'outline' only if requested."""

    if stroke_mode in ("fill", "outline", "centerline"):
        return stroke_mode
    if config is None:
        return "fill"
    custom_prompt = getattr(config, "custom_prompt", "") or ""
    prompt_delta = getattr(config, "prompt_delta", "") or ""
    style_preset = getattr(config, "style_preset", None)
    stitch_style = getattr(config, "stitch_style", None)
    if prompt_requests_outline(
        custom_prompt,
        prompt_delta,
        style_preset=style_preset,
        stitch_style=stitch_style,
    ):
        return "outline"
    return "fill"


def convert(
    path: Path,
    *,
    template: Path | None = None,
    keep_backup: bool = True,
    svg_path: Path | None = None,
    hoop_size_mm: str | None = None,
    settings: Any = None,
    force: bool = False,
    stroke_mode: str = "fill",
) -> bool:
    """Upgrade one .pes in place to #PES0090 with object records, own PEC, and SVG trailer.

    When ``force=True``, already-converted #PES0090 files are rebuilt from scratch
    (preferring the sibling ``design.stitch-only.pes`` backup as the PEC source).
    """

    path = Path(path)
    if not path.exists() or path.suffix.lower() != ".pes":
        return False
    if not force and looks_like_v9(path):
        return True
    if not tools_present():
        log.warning("pes objects: tools/pes-objects scripts not found; leaving %s as stitch data", path.name)
        return False
    line_tpl = template or template_path(settings)
    fill_tpl = fill_template_path(settings)
    if line_tpl is None and fill_tpl is None:
        log.info("pes objects: no PE-DESIGN template found, leaving %s as stitch data", path.name)
        return False

    backup = path.with_name(path.stem + ".stitch-only" + path.suffix)
    src_pes = backup if (force and backup.is_file() and not looks_like_v9(backup)) else path

    work = path.with_name(path.stem + ".v9work")
    work.mkdir(parents=True, exist_ok=True)
    staged = work / "objects.pes"
    final = work / "final.pes"
    python = sys.executable or "python3"

    try:
        # Resolve editable SVG so the upgraded #PES0090 retains its ZZSVG001 hybrid trailer.
        resolved_svg: Path | None = None
        if svg_path is not None and Path(svg_path).is_file():
            resolved_svg = Path(svg_path)
        else:
            sibling_svg = path.with_name("design_editable.svg")
            if sibling_svg.is_file():
                resolved_svg = sibling_svg
            else:
                embedded = _extract_embedded_svg(path) or _extract_embedded_svg(src_pes)
                if embedded:
                    extracted = work / "embedded.svg"
                    extracted.write_text(embedded, encoding="utf-8")
                    resolved_svg = extracted

        regions_json = path.with_name("regions.json")
        use_regions = (
            mode(settings) != "runs"
            and regions_json.is_file()
            and resolved_svg is not None
            and fill_tpl is not None
            and (OBJ / "re9" / "build_v9_regions.py").is_file()
        )
        ok = False
        out = ""
        used_mode = "runs"
        if use_regions:
            resolved_stroke_mode = stroke_mode if stroke_mode in ("fill", "outline", "centerline") else "fill"
            # One closed fill object per Stage 3 region by default (stroke_mode='fill')
            # so every object is edited in PE-DESIGN's Region Sew panel; switches to
            # running-stitch outline only when explicitly requested by prompt/lineart.
            ok, out = _run(
                [
                    python,
                    str(OBJ / "re9" / "build_v9_regions.py"),
                    "--svg",
                    str(resolved_svg),
                    "--regions",
                    str(regions_json),
                    "--template",
                    str(fill_tpl),
                    "--out",
                    str(staged),
                    "--split-subpaths",
                    "--stroke-mode",
                    resolved_stroke_mode,
                ]
            )
            if ok and staged.exists():
                used_mode = "regions"
            else:
                log.warning("pes objects: region build failed for %s (%s); falling back to runs mode", path.name, out)
                staged.unlink(missing_ok=True)

        if not (ok and staged.exists()):
            if line_tpl is None or not (OBJ / "re6" / "build_v9_runs.py").is_file():
                log.warning("pes objects: no line template available for fallback on %s", path.name)
                return False
            ok, out = _run(
                [
                    python,
                    str(OBJ / "re6" / "build_v9_runs.py"),
                    "--in",
                    str(src_pes),
                    "--template",
                    str(line_tpl),
                    "--out",
                    str(staged),
                    "--budget",
                    "0",
                    "--palette-from-design",
                ]
            )
            used_mode = "runs"
        if not ok or not staged.exists():
            log.warning("pes objects: element build failed for %s: %s", path.name, out)
            return False

        graft_cmd = [
            python,
            str(OBJ / "re7" / "graft_pec.py"),
            "--src",
            str(src_pes),
            "--container",
            str(staged),
            "--out",
            str(final),
        ]
        if hoop_size_mm and "x" in hoop_size_mm.lower():
            graft_cmd.extend(["--hoop", hoop_size_mm])
        if resolved_svg is not None:
            graft_cmd.extend(["--svg", str(resolved_svg)])

        ok, out = _run(graft_cmd)
        if not ok or not final.exists():
            log.warning("pes objects: PEC graft failed for %s: %s", path.name, out)
            return False

        if not looks_like_v9(final):
            log.warning("pes objects: %s did not come back as a v9 container", path.name)
            return False

        if keep_backup and not backup.exists() and not looks_like_v9(path):
            shutil.copy2(path, backup)
        shutil.copy2(final, path)
        log.info(
            "pes objects: %s upgraded to v9 (%s mode, hybrid_svg=%s)",
            path.name,
            used_mode,
            resolved_svg is not None,
        )
        return True
    finally:
        shutil.rmtree(work, ignore_errors=True)


def upgrade_many(
    paths,
    *,
    svg_path: Path | None = None,
    hoop_size_mm: str | None = None,
    settings: Any = None,
    force: bool = False,
    stroke_mode: str = "fill",
) -> dict[str, bool]:
    result: dict[str, bool] = {}
    if not enabled(settings):
        return result
    for raw in paths:
        p = Path(raw)
        if p.suffix.lower() == ".pes":
            try:
                result[str(p)] = convert(
                    p,
                    svg_path=svg_path,
                    hoop_size_mm=hoop_size_mm,
                    settings=settings,
                    force=force,
                    stroke_mode=stroke_mode,
                )
            except Exception as exc:  # noqa: BLE001 - never fail an export over this
                log.warning("pes objects: %s skipped: %s", p, exc)
                result[str(p)] = False
    return result