"""Stage 0 - photo analysis, automatic thread/stitch planning and visual verification.

Plan-first pipeline (generation_mode="ai_planned"):

1. analyse the source photo (foreground colour structure, region geometry)
2. recommend a real-thread palette + per-region stitch settings automatically
3. lock Stage-1 generation to that palette so the artwork is *born* in the target
   thread colours instead of being quantised down afterwards
4. verify the generated artwork visually (colour fidelity + background cleanliness)
   before it is allowed to reach digitization

Everything here is deterministic and local; no AI call is made by the planner.
"""

from __future__ import annotations

import logging
from typing import Any

import cv2
import numpy as np

from app.pipeline.palettes import rgb_to_hex, rgb_to_lab, snap_palette
from app.pipeline.stage2_quantize import _remove_background, _resize

log = logging.getLogger(__name__)

# Perceptual tolerance (CIELAB Delta-E) for "this pixel already matches the plan".
FIDELITY_DELTA_E = 12.0
# Hard gates: below these the artwork is rejected before digitization.
MIN_COLOR_FIDELITY = 0.60
MIN_BG_CLEAN = 0.90


def _foreground(image_bytes: bytes, working_size: int) -> tuple[np.ndarray, np.ndarray]:
    """Return (rgb uint8, alpha uint8) of the photo with background keyed out."""
    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if bgr is None:
        raise ValueError("cannot decode source photo")
    bgr = _resize(bgr, working_size)
    alpha, _mode = _remove_background(bgr, "auto_white")
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    return rgb, alpha


def _adaptive_k(lab_pixels: np.ndarray, k_max: int = 10) -> int:
    """Elbow method over K-Means inertia to pick a colour count that fits the photo."""
    best_k, prev_inertia = 4, None
    for k in range(3, k_max + 1):
        criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0)
        _compact, _labels, centers = cv2.kmeans(
            lab_pixels.astype(np.float32), k, None, criteria, 3, cv2.KMEANS_PP_CENTERS
        )
        inertia = float(
            np.sum((lab_pixels - centers[_labels.ravel()]) ** 2)
        )
        if prev_inertia is not None and prev_inertia > 0:
            drop = (prev_inertia - inertia) / prev_inertia
            if drop < 0.12:  # adding another colour buys little -> stop
                best_k = k - 1
                break
        best_k = k
        prev_inertia = inertia
    return int(max(4, min(k_max, best_k)))


def _principal_angle(mask: np.ndarray) -> float:
    """Orientation (deg, 0-180) of a region's principal axis, for directional tatami."""
    ys, xs = np.nonzero(mask)
    if len(xs) < 8:
        return 45.0
    pts = np.stack([xs, ys], axis=1).astype(np.float64)
    pts -= pts.mean(axis=0)
    cov = np.cov(pts.T)
    evals, evecs = np.linalg.eigh(cov)
    major = evecs[:, int(np.argmax(evals))]
    angle = float(np.degrees(np.arctan2(major[1], major[0]))) % 180.0
    return round(angle, 1)


def recommend_plan(
    image_bytes: bytes,
    *,
    thread_brand: str = "brother",
    style_preset: str = "flat_patch",
    working_size: int = 1024,
) -> dict[str, Any]:
    """Analyse the photo and return an automatic thread + stitch plan."""
    from app.prompts.presets import get_preset

    rgb, alpha = _foreground(image_bytes, working_size)
    fg = alpha > 0
    pixels = rgb[fg]
    if pixels.shape[0] < 64:
        raise ValueError("photo has almost no foreground after background removal")
    lab = rgb_to_lab(pixels)
    k = _adaptive_k(lab)

    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.5)
    _compact, labels, centers_lab = cv2.kmeans(
        lab.astype(np.float32), k, None, criteria, 5, cv2.KMEANS_PP_CENTERS
    )
    labels = labels.ravel()
    # cluster centre LAB -> RGB via inverse of our forward transform approximation:
    # reuse nearest-thread snapping on the mean RGB of each cluster instead (stable).
    cluster_rgb = []
    counts = []
    for i in range(k):
        sel = labels == i
        counts.append(int(sel.sum()))
        cluster_rgb.append(pixels[sel].mean(axis=0))
    snapped = snap_palette(cluster_rgb, thread_brand)

    total = float(sum(counts)) or 1.0
    palette: list[dict[str, Any]] = []
    for cluster_idx, (entry, n) in enumerate(zip(snapped, counts)):
        rec = dict(entry)
        rec["area_pct"] = round(100.0 * n / total, 2)
        rec["_cluster"] = cluster_idx
        palette.append(rec)
    palette.sort(key=lambda r: r["area_pct"], reverse=True)
    label_map = labels.reshape(rgb.shape[:2])

    # roles: biggest = base, lightest = highlight, darkest = shadow
    def _lum(rec: dict[str, Any]) -> float:
        r, g, b = rec["rgb"]
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    base = palette[0]
    highlight = max(palette, key=_lum)
    shadow = min(palette, key=_lum)
    for rec in palette:
        rec["role"] = (
            "base" if rec is base else "highlight" if rec is highlight else "shadow" if rec is shadow else "mid"
        )

    preset = get_preset(style_preset)
    stitch_style = "contour" if style_preset == "minimal_lineart" else "fill"
    outline_mode = preset.outline_mode

    # per-colour stitch layering: base follows fur direction, highlight crosses it,
    # shadow is sewn denser for thickness.
    overrides: dict[str, Any] = {}
    base_angle = 45.0
    for rec in palette:
        code = rec.get("thread_code")
        if not code:
            continue
        key = f"color:{code}"
        if rec["role"] == "base":
            region_mask = (label_map == rec["_cluster"]) & fg
            base_angle = _principal_angle(region_mask)
            overrides[key] = {"angle_deg": base_angle}
        elif rec["role"] == "highlight":
            overrides[key] = {"angle_deg": round((base_angle + 90.0) % 180.0, 1)}
        elif rec["role"] == "shadow":
            overrides[key] = {"density_mm": 0.35}

    rationale = [
        f"自适应色数 k={k}（肘部法）：照片色彩结构需要 {k} 个感知色组。",
        f"线色吸附到 {thread_brand} 真实线号，最大面积色作为主色。",
        f"主色填充角 {base_angle}°（顺毛发主轴），高光交叉 +90°，阴影加密 0.35mm。",
        f"轮廓模式取自风格预设 {style_preset}：{outline_mode}。",
    ]
    return {
        "palette": palette,
        "max_colors": len(palette),
        "stitch_style": stitch_style,
        "outline_mode": outline_mode,
        "region_overrides": overrides,
        "rationale": rationale,
        "analysis": {"foreground_px": int(fg.sum()), "k": k},
    }


def visual_check(
    art_rgb: np.ndarray,
    alpha: np.ndarray,
    palette: list[dict[str, Any]],
) -> dict[str, Any]:
    """Measure colour fidelity + background cleanliness of generated art vs the plan.

    Runs BEFORE digitization; a hard failure blocks the pipeline so a bad artwork
    never silently becomes a stitch file.
    """
    fg = alpha > 0
    warnings: list[str] = []
    if not palette or fg.sum() == 0:
        return {"passed": False, "color_fidelity_pct": 0.0, "mean_delta_e": 999.0,
                "bg_clean_pct": 0.0, "warnings": ["no foreground or empty palette"]}

    thread_rgb = np.array([rec["rgb"] for rec in palette], dtype=np.float64)
    thread_lab = rgb_to_lab(thread_rgb)
    pix_lab = rgb_to_lab(art_rgb[fg])
    # nearest planned thread per pixel
    d = np.linalg.norm(pix_lab[:, None, :] - thread_lab[None, :, :], axis=2)
    nearest = d.min(axis=1)
    fidelity = float(np.mean(nearest <= FIDELITY_DELTA_E))
    mean_de = float(nearest.mean())

    # background cleanliness: border ring should be (near-)white
    h, w = alpha.shape
    ring = np.zeros_like(alpha, dtype=bool)
    t = max(2, min(h, w) // 40)
    ring[:t, :] = True
    ring[-t:, :] = True
    ring[:, :t] = True
    ring[:, -t:] = True
    border_rgb = art_rgb[ring]
    near_white = (border_rgb.min(axis=1) >= 235) & (border_rgb.max(axis=1) - border_rgb.min(axis=1) <= 20)
    bg_clean = float(near_white.mean()) if border_rgb.size else 1.0

    if fidelity < MIN_COLOR_FIDELITY:
        warnings.append(f"色彩保真 {fidelity:.0%} 低于门槛 {MIN_COLOR_FIDELITY:.0%}：生成稿偏离规划线色。")
    if bg_clean < MIN_BG_CLEAN:
        warnings.append(f"背景干净度 {bg_clean:.0%} 低于门槛 {MIN_BG_CLEAN:.0%}：抠图残留/ halo。")
    if mean_de > FIDELITY_DELTA_E:
        warnings.append(f"平均 Delta-E {mean_de:.1f} 偏大：建议收紧生成提示词或增加色数。")

    passed = fidelity >= MIN_COLOR_FIDELITY and bg_clean >= MIN_BG_CLEAN
    return {
        "passed": bool(passed),
        "color_fidelity_pct": round(fidelity, 4),
        "mean_delta_e": round(mean_de, 2),
        "bg_clean_pct": round(bg_clean, 4),
        "warnings": warnings,
    }
