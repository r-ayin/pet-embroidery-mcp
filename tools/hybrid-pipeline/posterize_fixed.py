"""Posterize onto an explicit set of Brother PEC thread indices."""
import re
import sys

import cv2
import numpy as np

import os
PALETTE_SRC = os.environ.get("PEC_PALETTE_SRC", os.path.join(os.path.dirname(__file__), "../../rust/crates/pes-core/src/palette.rs"))


def load():
    text = open(PALETTE_SRC, encoding="utf-8").read()
    rows = re.findall(r"\((\d+),\s*(\d+),\s*(\d+)\)", text)
    return [(int(a), int(b), int(c)) for a, b, c in rows]


def main(src, dst, indices, min_frac=0.0004):
    pal = load()
    chosen = [pal[i] for i in indices]
    print("chosen threads:", [(i, pal[i]) for i in indices])
    bgr_pal = np.array([(b, g, r) for (r, g, b) in chosen], np.uint8)
    lab_pal = cv2.cvtColor(bgr_pal.reshape(1, -1, 3), cv2.COLOR_BGR2LAB).reshape(-1, 3).astype(np.float32)
    BG = len(chosen)

    img = cv2.imread(src, cv2.IMREAD_UNCHANGED)
    bgr = img[:, :, :3] if img.shape[2] == 4 else img
    alpha = img[:, :, 3] if img.shape[2] == 4 else np.full(img.shape[:2], 255, np.uint8)
    h, w = bgr.shape[:2]
    white = (bgr.min(axis=2) > 228) & ((bgr.max(axis=2).astype(int) - bgr.min(axis=2).astype(int)) < 22)
    bg = white | (alpha < 128)

    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32).reshape(-1, 3)
    labels = np.zeros(lab.shape[0], np.uint8)
    for i in range(0, lab.shape[0], 150000):
        ch = lab[i:i+150000]
        labels[i:i+150000] = ((ch[:, None, :] - lab_pal[None, :, :]) ** 2).sum(axis=2).argmin(axis=1).astype(np.uint8)
    labels = labels.reshape(h, w)
    labels[bg] = BG

    labels = cv2.medianBlur(labels, 5)

    min_px = max(200, int(h * w * min_frac))
    big = np.zeros((h, w), np.uint8)
    for c in np.unique(labels):
        mask = (labels == c).astype(np.uint8)
        n, comp, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
        for i in range(1, n):
            if stats[i, cv2.CC_STAT_AREA] >= min_px:
                big[comp == i] = 1
    small = (big == 0).astype(np.uint8)
    if small.any():
        _, near = cv2.distanceTransformWithLabels(small, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
        zero = np.flatnonzero(small.reshape(-1) == 0)
        table = labels.reshape(-1)[zero]
        mapped = table[(near.reshape(-1) - 1).clip(0, table.size - 1)]
        labels = np.where(small == 1, mapped.reshape(h, w), labels)

    out = np.full((h, w, 3), 255, np.uint8)
    for c in range(BG):
        r, g, b = chosen[c]
        out[labels == c] = (b, g, r)
    cv2.imwrite(dst, out)
    print("wrote", dst)


if __name__ == "__main__":
    idx = [int(x) for x in sys.argv[3].split(",")]
    main(sys.argv[1], sys.argv[2], idx)
