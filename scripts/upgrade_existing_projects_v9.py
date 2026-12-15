#!/usr/bin/env python3
"""Batch-upgrade all existing project revisions' design.pes to the latest v9 object format.

Usage::

    python scripts/upgrade_existing_projects_v9.py --dry-run
    python scripts/upgrade_existing_projects_v9.py --force
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import pes_v9  # noqa: E402
from app.config import get_settings  # noqa: E402


def _read_hoop(rev_dir: Path) -> str | None:
    for candidate in ("worksheet.json", "regions.json"):
        fp = rev_dir / candidate
        if not fp.is_file():
            continue
        try:
            doc = json.loads(fp.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if isinstance(doc, dict):
            hoop = doc.get("hoop_size_mm") or (doc.get("meta") or {}).get("hoop_size_mm")
            if isinstance(hoop, str) and "x" in hoop.lower():
                return hoop
    return None


def _count_v9_elements(pes_path: Path) -> int | None:
    if not pes_v9.looks_like_v9(pes_path):
        return None
    try:
        tools_re8 = ROOT / "tools" / "pes-objects" / "re8"
        if str(tools_re8) not in sys.path:
            sys.path.insert(0, str(tools_re8))
        import split_elements_v2 as se2

        return se2.parse(str(pes_path))["count"]
    except Exception:  # noqa: BLE001
        return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Batch-upgrade existing data/projects/*/rev_*/design.pes to v9")
    ap.add_argument("--data-dir", type=Path, default=None, help="Override DATA_DIR (default: settings.resolved_data_dir)")
    ap.add_argument("--force", action="store_true", help="Rebuild already-v9 files using current build_v9_regions rules")
    ap.add_argument("--dry-run", action="store_true", help="Report what would be upgraded without modifying files")
    args = ap.parse_args(argv)

    settings = get_settings()
    data_dir = (args.data_dir or settings.resolved_data_dir).resolve()
    projects_dir = data_dir / "projects"
    if not projects_dir.is_dir():
        print(f"No projects directory at {projects_dir}")
        return 0

    st = pes_v9.status(settings)
    print(f"v9 status : ready={st['ready']} mode={st['effective_mode']} fill_tpl={st['fill_template_name']}")
    if not st["ready"] and not args.dry_run:
        print(f"ERROR: {st['reason']}", file=sys.stderr)
        return 2

    candidates = sorted(projects_dir.glob("*/rev_*/design.pes"))
    upgraded = 0
    skipped = 0
    failed = 0

    for pes_path in candidates:
        rev_dir = pes_path.parent
        rel = pes_path.relative_to(projects_dir)
        was_v9 = pes_v9.looks_like_v9(pes_path)
        before_cnt = _count_v9_elements(pes_path)
        has_regions = (rev_dir / "regions.json").is_file() and (rev_dir / "design_editable.svg").is_file()

        if was_v9 and not args.force:
            skipped += 1
            print(f"  [SKIP] {rel}  (already v9, elems={before_cnt})")
            continue

        if args.dry_run:
            print(
                f"  [PLAN] {rel}  (was_v9={was_v9}, elems={before_cnt}, "
                f"mode={'regions' if has_regions else 'runs'})"
            )
            upgraded += 1
            continue

        hoop = _read_hoop(rev_dir)
        ok = pes_v9.convert(
            pes_path,
            keep_backup=True,
            hoop_size_mm=hoop,
            settings=settings,
            force=args.force,
        )
        if ok:
            after_cnt = _count_v9_elements(pes_path)
            upgraded += 1
            print(f"  [ OK ] {rel}  (elems: {before_cnt} -> {after_cnt}, size={pes_path.stat().st_size} B)")
        else:
            failed += 1
            print(f"  [FAIL] {rel}")

    print(
        f"\nSummary: total={len(candidates)} upgraded={upgraded} skipped={skipped} failed={failed}"
        + (" (dry-run)" if args.dry_run else "")
    )
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
