"""Visual audit for a built design: numbers instead of "looks fine to me".

    python visual_audit.py ORIGINAL.png PREVIEW.png [--headless-metrics]

Checks the stitched preview against the source artwork and prints:
  * geometry   subject bounding boxes, aspect ratio error
  * silhouette IoU between the two subjects
  * structure  96x96 luma correlation
  * weight     share of near-black pixels (outline thickness proxy)
  * face       share of skin thread in the face box, when --face-box is given

Exit code is 1 when a check falls outside its threshold, so a pipeline can stop.

Lessons baked in (2026-12-12, the portrait run):
  * A palette chosen by nearest-colour alone lets a light garment colour steal the
    face: Beige(239,227,185) beat Tan(208,166,96) on skin highlights. Always check
    the face box afterwards, and keep skin and garment colours apart in Lab.
  * Median/mode filters at 5x5 and 7x7 fatten outlines and erase hair strands:
    compare the near-black share before shipping.
  * Below roughly 5 mm per eye the tracer cannot hold a face; raising the pixel
    resolution helps detail, not physical size.
"""

from __future__ import annotations

import argparse
import sys

import numpy as np
from PIL import Image

MIN_IOU = 0.70
MIN_LUMA = 0.88
MAX_ASPECT_ERROR = 0.03
MAX_DARK_DELTA = 0.06


def subject(im: Image.Image, inset: tuple[int, int, int, int] | None) -> tuple[Image.Image, np.ndarray]:
    """Crop to the artwork and return (crop, mask)."""

    im = im.convert("RGB")
    if inset:
        im = im.crop(inset)
    a = np.asarray(im).astype(np.int16)
    if inset:                     # the preview sits on a tinted panel
        bg = np.array([np.bincount(a[:, :, c].ravel()).argmax() for c in range(3)])
        m = np.abs(a - bg).max(axis=2) > 18
    else:                         # the artwork sits on white
        m = a.min(axis=2) < 245
    ys, xs = np.nonzero(m)
    if xs.size == 0 or ys.size == 0:
        raise ValueError("no foreground subject pixels found in image")
    box = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)
    return im.crop(box), m[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]


def audit(orig_path: str, prev_path: str, inset, face_box, skin_rgb, tol) -> int:
    try:
        o, mo = subject(Image.open(orig_path), None)
        p, _ = subject(Image.open(prev_path), inset)
    except ValueError as exc:
        print(f"FAIL\n  - {exc}")
        return 1
    problems: list[str] = []

    aspect_o = o.width / o.height
    aspect_p = p.width / p.height
    aspect_err = abs(aspect_p - aspect_o) / aspect_o
    print(f"subject      original {o.size}  stitched {p.size}")
    print(f"aspect       {aspect_o:.3f} vs {aspect_p:.3f}  (error {aspect_err * 100:.1f}%)")
    if aspect_err > MAX_ASPECT_ERROR:
        problems.append(f"aspect error {aspect_err * 100:.1f}% > {MAX_ASPECT_ERROR * 100:.0f}%")

    q = p.resize((o.width, int(p.height * o.width / p.width)), Image.LANCZOS)
    H = max(o.height, q.height)
    co = Image.new("RGB", (o.width, H), (255, 255, 255))
    co.paste(o, (0, 0))
    cp = Image.new("RGB", (q.width, H), (255, 255, 255))
    cp.paste(q, (0, 0))

    mo_c = np.zeros((H, o.width), bool)
    mo_c[: o.height] = mo
    mp_c = np.asarray(cp).astype(np.int16).min(axis=2) < 250

    union = int(np.logical_or(mo_c, mp_c).sum())
    iou = float(np.logical_and(mo_c, mp_c).sum()) / union if union > 0 else 0.0
    print(f"silhouette   IoU {iou:.3f}")
    if iou < MIN_IOU:
        problems.append(f"silhouette IoU {iou:.3f} < {MIN_IOU}")

    g = np.asarray(co.convert("L").resize((96, 96), Image.LANCZOS), np.float32)
    h = np.asarray(cp.convert("L").resize((96, 96), Image.LANCZOS), np.float32)
    g = (g - g.mean()) / (g.std() + 1e-6)
    h = (h - h.mean()) / (h.std() + 1e-6)
    luma = float((g * h).mean())
    print(f"structure    luma correlation {luma:.3f}")
    if luma < MIN_LUMA:
        problems.append(f"luma correlation {luma:.3f} < {MIN_LUMA}")

    dark_o = float(np.less(np.asarray(co).max(axis=2), 60).mean())
    dark_p = float(np.less(np.asarray(cp).max(axis=2), 60).mean())
    print(f"weight       near-black {dark_o * 100:.1f}% vs {dark_p * 100:.1f}%")
    if abs(dark_p - dark_o) > MAX_DARK_DELTA:
        problems.append(
            f"outline weight off by {(dark_p - dark_o) * 100:+.1f} points (limit {MAX_DARK_DELTA * 100:.0f})"
        )

    if face_box:
        x0, y0, x1, y1 = face_box
        crop = np.asarray(q.crop((int(x0 * q.width), int(y0 * q.height), int(x1 * q.width), int(y1 * q.height))))
        flat = crop.reshape(-1, 3).astype(np.int16)
        d = np.abs(flat - np.array(skin_rgb, np.int16)).max(axis=1)
        share = float((d <= tol).mean())
        print(f"face         skin thread share {share * 100:.1f}% (tolerance {tol})")
        if share < 0.4:
            problems.append(
                f"face carries only {share * 100:.1f}% skin thread: a garment colour is stealing the skin"
            )

    if problems:
        print("\nFAIL")
        for p_ in problems:
            print(f"  - {p_}")
        return 1
    print("\nPASS")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("original")
    ap.add_argument("preview")
    ap.add_argument("--inset", default="140,95,1060,1550", help="hoop frame inset inside the preview")
    ap.add_argument(
        "--face-box",
        default="",
        help="normalised x0,y0,x1,y1 for portrait skin check (empty disables face check)",
    )
    ap.add_argument("--skin", default="208,166,96", help="expected skin thread RGB")
    ap.add_argument("--tol", type=int, default=28)
    args = ap.parse_args()
    inset = tuple(int(v) for v in args.inset.split(",")) if args.inset else None
    face = tuple(float(v) for v in args.face_box.split(",")) if args.face_box else None
    skin = tuple(int(v) for v in args.skin.split(","))
    return audit(args.original, args.preview, inset, face, skin, args.tol)


if __name__ == "__main__":
    sys.exit(main())
