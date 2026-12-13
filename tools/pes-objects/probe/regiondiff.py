import sys
import cv2
import numpy as np

a = cv2.imread(sys.argv[1]); b = cv2.imread(sys.argv[2])
x0, y0, x1, y1 = [int(v) for v in sys.argv[3:7]]
ra, rb = a[y0:y1, x0:x1], b[y0:y1, x0:x1]
d = cv2.absdiff(ra, rb)
mask = (d.max(axis=2) > 12)
print(f"region x{x0}-{x1} y{y0}-{y1}: changed={int(mask.sum())} ({mask.mean()*100:.3f}%)")
ys, xs = np.where(mask)
if len(xs):
    print(f"   change bbox within region: x {xs.min()+x0}..{xs.max()+x0} y {ys.min()+y0}..{ys.max()+y0}")
cv2.imwrite("/root/zzwork/diffmask.png", (mask * 255).astype(np.uint8))
