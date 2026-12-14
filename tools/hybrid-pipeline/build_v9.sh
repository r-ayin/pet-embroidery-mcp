#!/bin/bash
# Design PES -> PE-DESIGN v9 file whose stitches are editable parametric objects.
#
#   ./build_v9.sh design.pes out_dir [points_per_block]
#
# V9_MODE=blocks (default) -> one CEmbLine per colour block (compact sewing order)
# V9_MODE=runs             -> one CEmbLine per stitch run (no false joins, 155 objects)
#
# Verified on PE-DESIGN NEXT 9.13: opens under its own name, no runtime error, and
# the status bar shows stitches PE-DESIGN recomputes from the objects.
set -euo pipefail

DESIGN=${1:?design .pes}
OUTDIR=${2:?output directory}
BUDGET=${3:-800}
MODE=${V9_MODE:-blocks}

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
OBJ="$ROOT/tools/pes-objects"
PY=${PYTHON:-$ROOT/.venv/bin/python}
TEMPLATE=${V9_TEMPLATE:-"/mnt/c/Program Files (x86)/Common Files/BIL/PE-DESIGN NEXT/Sample/Layout & Editing/StemAndCandlewick_Sample.pes"}

STEM="$(basename "${DESIGN%.pes}")"
mkdir -p "$OUTDIR"
V9="$OUTDIR/$STEM-v9-$MODE.pes"
V9C="$OUTDIR/$STEM-v9-$MODE-color.pes"

if [ "$MODE" = "runs" ]; then
  "$PY" "$OBJ/re6/build_v9_runs.py" --in "$DESIGN" --template "$TEMPLATE" --out "$V9" --budget "$BUDGET" 2>&1 | tail -4
else
  "$PY" "$OBJ/re4/build_v9.py" --src "$DESIGN" --template "$TEMPLATE" --out "$V9" --budget "$BUDGET" 2>&1 | tail -4
fi

COLORS=$("$PY" "$OBJ/re5/palette_from_design.py" "$DESIGN")
echo "block colours: $COLORS"
"$PY" "$OBJ/re5/color_map.py" --in "$V9" --out "$V9C" --colors "$COLORS" 2>&1 | tail -3

"$PY" "$OBJ/re2/split_elements.py" "$V9C" --verify
echo "OK -> $V9C"