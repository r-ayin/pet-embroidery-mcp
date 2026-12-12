"""Re-verify PE-Design tolerance for the hybrid trailer before trusting a container change.

    python pe_probe.py baseline.pes outdir/

Writes two probes from a .pes that PE-Design itself saved:
  probe_A_trailer.pes  payload appended after the PEC section (container mode A)
  probe_B_gap.pes      payload inserted before pec_offset, offset patched (mode B)

Open each in PE-Design by hand; whichever still shows the design and the correct
stitch count decides the mode. Verified 2026-12-12 with PE-DESIGN NEXT 9.x (zh-CN):
probe A opened with the design intact, so mode A is the shipping choice.
"""

import struct
import sys
from pathlib import Path

DUMMY = b"ZZTEST" + b"\x00" * 2048


def probes(baseline: Path, outdir: Path) -> None:
    raw = baseline.read_bytes()
    if raw[:8] != b"#PES0001" and not raw[:8].startswith(b"#PES"):
        raise SystemExit(f"{baseline} is not a PES file (magic {raw[:8]!r})")
    pec_offset = struct.unpack("<I", raw[8:12])[0]
    outdir.mkdir(parents=True, exist_ok=True)

    (outdir / "probe_A_trailer.pes").write_bytes(raw + DUMMY)

    gap = len(DUMMY)
    patched = struct.pack("<I", pec_offset + gap) + raw[12:]
    probe_b = raw[:8] + patched[: 4] + raw[12:pec_offset] + DUMMY + raw[pec_offset:]
    (outdir / "probe_B_gap.pes").write_bytes(probe_b)

    print(f"baseline {baseline.name}: {len(raw)} bytes, pec_offset {pec_offset}")
    print(f"wrote {outdir/'probe_A_trailer.pes'}")
    print(f"wrote {outdir/'probe_B_gap.pes'}")


if __name__ == "__main__":
    probes(Path(sys.argv[1]), Path(sys.argv[2]))
