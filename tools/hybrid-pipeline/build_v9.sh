#!/bin/bash
# Design PES -> PE-DESIGN v9 file whose colour blocks are editable parametric objects.
#
#   ./build_v9.sh design.pes out_dir [points_per_block]
#
# Steps: block stitches -> one CEmbLine object per colour block -> v9 container
# (template header + count + elements + residue + object table + PEC) -> per-object
# thread colour -> verify with the element splitter.
#
# Verified on PE-DESIGN NEXT 9.13: opens with the file's own name, no runtime
# error, and the status bar shows stitches PE-DESIGN recomputes from the objects.
set -euo pipefail

DESIGN=${1:?design .pes}
OUTDIR=${2:?output directory}
BUDGET=${3:-800}

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
OBJ="$ROOT/tools/pes-objects"
PY=${PYTHON:-$ROOT/.venv/bin/python}
TEMPLATE=${V9_TEMPLATE:-"/mnt/c/Program Files (x86)/Common Files/BIL/PE-DESIGN NEXT/Sample/Layout & Editing/StemAndCandlewick_Sample.pes"}

STEM="$(basename "${DESIGN%.pes}")"
mkdir -p "$OUTDIR"
V9="$OUTDIR/$STEM-v9.pes"
V9C="$OUTDIR/$STEM-v9-color.pes"

"$PY" "$OBJ/re4/build_v9.py" --src "$DESIGN" --template "$TEMPLATE" --out "$V9" --budget "$BUDGET" 2>&1 | tail -4

COLORS=$("$PY" "$OBJ/re5/palette_from_design.py" "$DESIGN")
echo "block colours: $COLORS"
"$PY" "$OBJ/re5/color_map.py" --in "$V9" --out "$V9C" --colors "$COLORS" 2>&1 | tail -3

"$PY" "$OBJ/re2/split_elements.py" "$V9C" --verify
echo "OK -> $V9C"
