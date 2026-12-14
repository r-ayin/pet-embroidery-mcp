#!/bin/bash
# Design PES -> PE-DESIGN v9 file whose stitches are editable parametric objects,
# with the design's own PEC grafted back so machines sew the exact source stitches.
#
#   ./build_v9.sh design.pes out_dir [points_per_block]
#
# V9_MODE=runs (default) -> one CEmbLine per stitch run (no false joins)
# V9_MODE=blocks         -> one CEmbLine per colour block (compact sewing order)
# V9_SVG=design.svg      -> optional editable SVG to embed as ZZSVG001 trailer
#
# Verified on PE-DESIGN NEXT 9.13: opens under its own name, no runtime error, and
# the status bar shows stitches PE-DESIGN recomputes from the objects.
set -euo pipefail

DESIGN=${1:?design .pes}
OUTDIR=${2:?output directory}
BUDGET=${3:-0}
MODE=${V9_MODE:-runs}

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
OBJ="$ROOT/tools/pes-objects"
PY=${PYTHON:-$ROOT/.venv/bin/python}
if [ ! -x "$PY" ]; then
  PY=python3
fi
TEMPLATE=${V9_TEMPLATE:-}
if [ -z "$TEMPLATE" ]; then
  TEMPLATE=$("$PY" -c "from app.pes_v9 import template_path; p = template_path(); print(p or '')" 2>/dev/null || true)
fi
if [ -z "$TEMPLATE" ] || [ ! -f "$TEMPLATE" ]; then
  echo "error: no PE-DESIGN v9 template found; set V9_TEMPLATE=/path/to/StemAndCandlewick_Sample.pes" >&2
  exit 1
fi

STEM="$(basename "${DESIGN%.pes}")"
mkdir -p "$OUTDIR"
V9="$OUTDIR/$STEM-v9-$MODE.pes"
V9C="$OUTDIR/$STEM-v9-$MODE-color.pes"
FINAL="$OUTDIR/$STEM-v9-$MODE-final.pes"

if [ "$MODE" = "runs" ]; then
  "$PY" "$OBJ/re6/build_v9_runs.py" --in "$DESIGN" --template "$TEMPLATE" --out "$V9C" --budget "$BUDGET" --palette-from-design 2>&1 | tail -6
else
  "$PY" "$OBJ/re4/build_v9.py" --src "$DESIGN" --template "$TEMPLATE" --out "$V9" --budget "$BUDGET" 2>&1 | tail -4
  COLORS=$("$PY" "$OBJ/re5/palette_from_design.py" "$DESIGN")
  echo "block colours: $COLORS"
  "$PY" "$OBJ/re5/color_map.py" --in "$V9" --out "$V9C" --colors "$COLORS" 2>&1 | tail -3
fi

GRAFT_ARGS=(--src "$DESIGN" --container "$V9C" --out "$FINAL" --verify)
if [ -n "${V9_SVG:-}" ] && [ -f "${V9_SVG:-}" ]; then
  GRAFT_ARGS+=(--svg "$V9_SVG")
fi
"$PY" "$OBJ/re7/graft_pec.py" "${GRAFT_ARGS[@]}" 2>&1 | tail -8
"$PY" "$OBJ/re2/split_elements.py" "$FINAL" --verify
echo "OK -> $FINAL"