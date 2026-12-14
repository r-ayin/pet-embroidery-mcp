"""Print the design's colour-block palette as a comma separated #RRGGBB list."""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from scripts.audit_pes_pe_design import audit  # noqa: E402


def palette():
    src = (ROOT / "rust/crates/pes-core/src/palette.rs").read_text()
    return [(int(r), int(g), int(b)) for r, g, b in
            re.findall(r"\((\d+),\s*(\d+),\s*(\d+)\)", src)]


def main() -> int:
    path = Path(sys.argv[1])
    report = audit(path)
    idx = report["metrics"].get("brother_indices") or []
    pal = palette()
    colors = []
    for i in idx:
        rgb = pal[i - 1] if 1 <= i <= len(pal) else (204, 204, 204)
        colors.append("#%02X%02X%02X" % rgb)
    print(",".join(colors))
    return 0


if __name__ == "__main__":
    sys.exit(main())
