#!/bin/bash
# Image -> flat colours -> editable SVG objects -> one Hybrid PES.
#
#   ./build_hybrid.sh input.png output_dir [colours] [hoop]
#
# Produces output_dir/design-hybrid.pes plus its editable SVG, a stitch preview,
# the posterized source and an objects.json that maps every stitch to an object.
set -euo pipefail

IMG=${1:?input image}
OUT=${2:?output directory}
K=${3:-6}
HOOP=${4:-130x180}

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
ZIGZAG=${ZIGZAG_BIN:-$ROOT/../zigzag/target/release/zigzag}
PET=${PET_EMBROIDERY_BIN:-$ROOT/rust/target/release/pet-embroidery}

mkdir -p "$OUT"
python3 "$HERE/posterize.py" "$IMG" "$OUT/design-posterized.png" "$K"
"$ZIGZAG" convert "$OUT/design-posterized.png" -o "$OUT/design-hybrid.pes" \
  --embed-svg --objects --hoop "$HOOP"
"$ZIGZAG" convert "$OUT/design-hybrid.pes" -o "$OUT/design-preview.png" --hoop "$HOOP"
"$PET" unpack "$OUT/design-hybrid.pes" -o "$OUT/design-editable.svg"
"$PET" audit "$OUT/design-hybrid.pes" --hoop "$HOOP"
echo "objects: $(grep -c '<path' "$OUT/design-editable.svg")"
