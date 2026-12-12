"""Posterize a photo/patch image into K flat colours with island cleanup.

    python posterize.py in.png out.png 6 0.0004

Every region ends up big enough to sew and clean enough to trace, so the tracer
produces one editable object per colour instead of thousands of specks.
"""

from __future__ import annotations

import sys

import cv2
import numpy as np


def posterize(src: str, dst: str, k: int, min_frac: float = 0.0004) -> None:
    img = cv2.imread(src, cv2.IMREAD_UNCHANGED)
    bgr = img[:, :, :3] if img.shape[2] == 4 else img
    alpha = img[:, :, 3] if img.shape[2] == 4 else np.full(img.shape[:2], 255, np.uint8)
    h, w = bgr.shape[:2]

    white = (bgr.min(axis=2) > 228) & (
        (bgr.max(axis=2).astype(int) - bgr.min(axis=2).astype(int)) < 22
    )
    bg = white | (alpha < 128)
    fg = ~bg

    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    samples = lab[fg]
    rng = np.random.default_rng(23)
    idx = rng.choice(len(samples), size=min(80000, len(samples)), replace=False)
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 60, 0.35)
    _, _, centers = cv2.kmeans(samples[idx], k, None, crit, 10, cv2.KMEANS_PP_CENTERS)

    flat = lab.reshape(-1, 3)
    labels = np.zeros(len(flat), np.uint8)
    for i in range(0, len(flat), 200000):
        chunk = flat[i : i + 200000]
        d = ((chunk[:, None, :] - centers[None, :, :]) ** 2).sum(axis=2)
        labels[i : i + 200000] = d.argmin(axis=1).astype(np.uint8)
    labels = labels.reshape(h, w)
    labels[bg] = k

    labels = cv2.medianBlur(labels, 5)

    min_px = max(200, int(h * w * min_frac))
    big = np.zeros((h, w), np.uint8)
    for c in range(k + 1):
        mask = (labels == c).astype(np.uint8)
        n, comp, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
        for i in range(1, n):
            if stats[i, cv2.CC_STAT_AREA] >= min_px:
                big[comp == i] = 1

    small = (big == 0).astype(np.uint8)
    if small.any():
        _, near = cv2.distanceTransformWithLabels(
            small, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL
        )
        zero_idx = np.flatnonzero(small.reshape(-1) == 0)
        table = labels.reshape(-1)[zero_idx]
        mapped = table[(near.reshape(-1) - 1).clip(0, table.size - 1)]
        labels = np.where(small == 1, mapped.reshape(h, w), labels)

    centers_u8 = np.clip(centers, 0, 255).astype(np.uint8).reshape(1, k, 3)
    colors_bgr = cv2.cvtColor(centers_u8, cv2.COLOR_LAB2BGR).reshape(k, 3)
    out = np.full((h, w, 3), 255, np.uint8)
    for c in range(k):
        out[labels == c] = colors_bgr[c]
    cv2.imwrite(dst, out)
    print("palette:", [(c, tuple(int(v) for v in colors_bgr[c][::-1])) for c in range(k)])
    print("wrote", dst)


if __name__ == "__main__":
    posterize(
        sys.argv[1],
        sys.argv[2],
        int(sys.argv[3]) if len(sys.argv) > 3 else 6,
        float(sys.argv[4]) if len(sys.argv) > 4 else 0.0004,
    )
