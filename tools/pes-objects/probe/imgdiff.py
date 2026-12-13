import sys
import cv2
import numpy as np

a = cv2.imread(sys.argv[1])
b = cv2.imread(sys.argv[2])
if a is None or b is None:
    print("cannot read images"); raise SystemExit(1)
if a.shape != b.shape:
    print(f"size differs: {a.shape} vs {b.shape}"); raise SystemExit(1)
d = cv2.absdiff(a, b)
mask = (d.max(axis=2) > 12)
print(f"shape={a.shape} changed_pixels={int(mask.sum())} ({mask.mean()*100:.3f}% of frame)")
ys, xs = np.where(mask)
if len(xs):
    print(f"bbox of change: x {xs.min()}..{xs.max()}  y {ys.min()}..{ys.max()}")
