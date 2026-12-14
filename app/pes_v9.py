"""Rewrite a stitch-level PES as a PE-DESIGN v9 file with editable object records.

PE-DESIGN shows a design as parametric objects only when the container carries
object records (see tools/pes-objects/README.md). The digitizer writes plain v1/v6
stitch files, so every .pes we hand out is upgraded here: the stitches of the same
design are re-emitted as object elements, and the real PEC is grafted back so the
file still sews exactly what it showed.

Conversion needs a PE-DESIGN sample as the header template. Without one the file is
left untouched - a stitch-level PES is still valid, just not editable as shapes.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[1]
OBJ = ROOT / "tools" / "pes-objects"
FALLBACK_TEMPLATE = Path(
    "/mnt/c/Program Files (x86)/Common Files/BIL/PE-DESIGN NEXT/Sample/Layout & Editing/"
    "StemAndCandlewick_Sample.pes"
)


def template_path() -> Path | None:
    candidate = Path(os.environ.get("V9_TEMPLATE") or FALLBACK_TEMPLATE)
    return candidate if candidate.exists() else None


def enabled() -> bool:
    return os.environ.get("PES_OBJECTS", "1").lower() not in {"0", "off", "false"}


def _run(cmd: list[str], timeout: int = 900) -> tuple[bool, str]:
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    if done.returncode != 0:
        return False, (done.stderr or done.stdout or "").strip()[-800:]
    return True, done.stdout.strip()[-800:]


def looks_like_v9(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return fh.read(8) == b"#PES0090"
    except OSError:
        return False


def convert(path: Path, *, template: Path | None = None, keep_backup: bool = True) -> bool:
    """Upgrade one .pes in place. Returns True when the file now carries objects."""
    path = Path(path)
    if not path.exists() or path.suffix.lower() != ".pes":
        return False
    if looks_like_v9(path):
        return True
    tpl = template or template_path()
    if tpl is None:
        log.info("pes objects: no PE-DESIGN template found, leaving %s as stitch data", path.name)
        return False

    work = path.with_name(path.stem + ".v9work")
    work.mkdir(parents=True, exist_ok=True)
    staged = work / "objects.pes"
    final = work / "final.pes"
    python = sys.executable or "python3"

    ok, out = _run([python, str(OBJ / "re6" / "build_v9_runs.py"),
                    "--in", str(path), "--template", str(tpl),
                    "--out", str(staged), "--budget", "0", "--palette-from-design"])
    if not ok or not staged.exists():
        log.warning("pes objects: element build failed for %s: %s", path.name, out)
        return False

    ok, out = _run([python, str(OBJ / "re7" / "graft_pec.py"),
                    "--src", str(path), "--container", str(staged), "--out", str(final)])
    if not ok or not final.exists():
        log.warning("pes objects: PEC graft failed for %s: %s", path.name, out)
        return False

    if not looks_like_v9(final):
        log.warning("pes objects: %s did not come back as a v9 container", path.name)
        return False

    if keep_backup:
        backup = path.with_name(path.stem + ".stitch-only" + path.suffix)
        if not backup.exists():
            shutil.copy2(path, backup)
    shutil.copy2(final, path)
    shutil.rmtree(work, ignore_errors=True)
    log.info("pes objects: %s upgraded to v9 with object records", path.name)
    return True


def upgrade_many(paths) -> dict[str, bool]:
    result: dict[str, bool] = {}
    if not enabled():
        return result
    for raw in paths:
        p = Path(raw)
        if p.suffix.lower() == ".pes":
            try:
                result[str(p)] = convert(p)
            except Exception as exc:  # noqa: BLE001 - never fail an export over this
                log.warning("pes objects: %s skipped: %s", p, exc)
                result[str(p)] = False
    return result