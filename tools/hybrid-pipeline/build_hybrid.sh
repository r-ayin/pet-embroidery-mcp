#!/bin/bash
# Image -> flat colours -> editable SVG objects -> one Hybrid PES.
#
#   ./build_hybrid.sh input.png output_dir [colours] [hoop]
#
# Produces output_dir/design-hybrid.pes (PES v6 by default) plus its editable SVG,
# a stitch preview, the posterized source and an objects.json mapping every stitch.
#
# PES_VERSION=6 (default) re-encodes the engine's v1 output as v6: PE-DESIGN NEXT
# only enables its stitch-level commands (split / divide by colour / block) for a
# v6 object, verified 2026-12-13. PES_VERSION=1 keeps the raw v1 file.
set -euo pipefail

IMG=${1:?input image}
OUT=${2:?output directory}
K=${3:-6}
HOOP=${4:-130x180}
THREAD_SCALE=${THREAD_SCALE:-1}
PES_VERSION=${PES_VERSION:-6}

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
ZIGZAG=${ZIGZAG_BIN:-$ROOT/../zigzag/target/release/zigzag}
PET=${PET_EMBROIDERY_BIN:-$ROOT/rust/target/release/pet-embroidery}
PY=${PYTHON:-python3}

mkdir -p "$OUT"
# THREAD_IDS pins the posterisation to specific Brother PEC indices (e.g.
# "19,23,25,34,46,18"); without it the generic k-means posteriser picks colours,
# which the PEC writer then snaps to the nearest stock thread.
if [ -n "${THREAD_IDS:-}" ]; then
  "$PY" "$HERE/posterize_fixed.py" "$IMG" "$OUT/design-posterized.png" "$THREAD_IDS" "$THREAD_SCALE"
else
  "$PY" "$HERE/posterize.py" "$IMG" "$OUT/design-posterized.png" "$K"
fi

# The engine writes v1; the hybrid payload rides at the end of the file.
"$ZIGZAG" convert "$OUT/design-posterized.png" -o "$OUT/design-v1.pes" \
  --embed-svg --objects --hoop "$HOOP"

if [ "$PES_VERSION" = "6" ]; then
  "$PY" "$HERE/pes_v6.py" "$OUT/design-v1.pes" --out "$OUT/design-hybrid.pes"
else
  cp "$OUT/design-v1.pes" "$OUT/design-hybrid.pes"
fi

"$ZIGZAG" convert "$OUT/design-hybrid.pes" -o "$OUT/design-preview.png" --hoop "$HOOP"
"$PET" unpack "$OUT/design-hybrid.pes" -o "$OUT/design-editable.svg"
"$PET" audit "$OUT/design-hybrid.pes" --hoop "$HOOP"

# PE-Design oriented gate: header, PEC colour table, thumbnails, stitch limits.
"$PY" "$ROOT/scripts/audit_pes_pe_design.py" "$OUT/design-hybrid.pes" \
  || { echo "PE-Design audit failed"; exit 1; }

# Visual audit: numbers, not "looks fine to me". Fails the build on a palette that
# lets a garment colour steal the face, on a silhouette that drifted, and on an
# outline that the morphology fattened. Override the sample with FACE_BOX/SKIN_RGB.
# The face check needs a face box, so it only makes sense for portraits; strict
# mode turns it into a hard gate (STRICT_VISUAL=1).
if [ "${STRICT_VISUAL:-0}" = "1" ]; then
  "$PY" "$HERE/visual_audit.py" "$IMG" "$OUT/design-preview.png" \
    ${FACE_BOX:+--face-box "$FACE_BOX"} ${SKIN_RGB:+--skin "$SKIN_RGB"} \
    || { echo "visual audit failed: fix the palette / filters before shipping"; exit 1; }
else
  "$PY" "$HERE/visual_audit.py" "$IMG" "$OUT/design-preview.png" \
    ${FACE_BOX:+--face-box "$FACE_BOX"} ${SKIN_RGB:+--skin "$SKIN_RGB"} \
    || echo "visual audit reported issues (non-strict; set STRICT_VISUAL=1 to gate)"
fi

echo "objects: $(grep -c '<path' "$OUT/design-editable.svg")"
echo "pes version: $(head -c 8 "$OUT/design-hybrid.pes")"
