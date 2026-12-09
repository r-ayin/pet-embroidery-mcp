"""Stage 2 - deterministic background removal, CIELAB quantization and speck cleanup.

The pipeline is intentionally boring and reproducible:

1. resize longest side to working_size
2. key out the background (white flood, rembg or GrabCut fallback)
3. bilateral-denoise the foreground only
4. K-Means in CIELAB with a fixed RNG seed
5. merge every connected region smaller than min_region_px into its 8-neighbour majority
6. optionally snap cluster colours to real Brother / DMC / Madeira thread colours
7. write a crisp transparent PNG

No AI call, no randomness that survives the fixed seed, no floating-point palette drift.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image

from app.models import ProjectConfig
from app.pipeline.palettes import nearest_thread, rgb_to_hex, rgb_to_lab, snap_palette

log = logging.getLogger(__name__)

cv2.setRNGSeed(20240517)
_KMEANS_LOCK = threading.Lock()


class Stage2Error(RuntimeError):
    pass


@dataclass
class QuantizeResult:
    clean_path: Path
    width: int
    height: int
    foreground_ratio: float
    colors: list[dict[str, Any]] = field(default_factory=list)
    specks_removed: int = 0
    bg_mode_used: str = "auto_white"
    cluster_count: int = 0
    palette_source: str = "cluster"
    visual_check: dict[str, Any] | None = None


def _resize(image: np.ndarray, working_size: int) -> np.ndarray:
    height, width = image.shape[:2]
    longest = max(height, width)
    if working_size <= 0 or longest <= working_size:
        return image
    scale = working_size / float(longest)
    new_size = (max(1, round(width * scale)), max(1, round(height * scale)))
    interpolation = cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC
    return cv2.resize(image, new_size, interpolation=interpolation)


def _near_white_mask(bgr: np.ndarray) -> np.ndarray:
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    max_channel = rgb.max(axis=2)
    min_channel = rgb.min(axis=2)
    # strict near-white plus a slightly looser tolerance for AI anti-aliased halos
    strict = (min_channel >= 240) & (max_channel - min_channel <= 10)
    loose = (min_channel >= 228) & (max_channel - min_channel <= 18)
    mask = strict | loose
    return mask.astype(np.uint8)


def _border_connected(mask: np.ndarray) -> np.ndarray:
    """Keep only near-white connected components touching the image border."""

    num, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if num <= 1:
        return np.zeros_like(mask)
    height, width = mask.shape
    keep = np.zeros(num, dtype=bool)
    border_labels = set(labels[0, :].tolist()) | set(labels[-1, :].tolist())
    border_labels |= set(labels[:, 0].tolist()) | set(labels[:, -1].tolist())
    for label in border_labels:
        if label != 0:
            keep[label] = True
    # Huge white components anywhere are almost certainly background, keep them too.
    total = mask.size
    for label in range(1, num):
        if stats[label, cv2.CC_STAT_AREA] / float(total) > 0.35:
            keep[label] = True
    out = np.isin(labels, np.where(keep)[0]).astype(np.uint8)
    return out


def _remove_background(bgr: np.ndarray, mode: str) -> tuple[np.ndarray, str]:
    height, width = bgr.shape[:2]
    if mode == "none":
        return np.full((height, width), 255, np.uint8), "none"

    if mode == "auto_white":
        mask = _border_connected(_near_white_mask(bgr))
        # Do NOT morphologically close this mask: closing grows the white field and
        # would eat isolated thin foreground details (line-art strokes, whiskers,
        # small markings) before quantization ever sees them. Flood-filling only
        # the border-connected white component is already conservative.
        alpha = np.where(mask > 0, 0, 255).astype(np.uint8)
        return alpha, "auto_white"

    if mode == "rembg":
        try:
            from rembg import remove as rembg_remove

            pil = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
            cut = rembg_remove(pil)
            alpha = np.array(cut.split()[-1])
            if alpha.shape != (height, width):
                alpha = cv2.resize(alpha, (width, height), interpolation=cv2.INTER_NEAREST)
            return (alpha > 127).astype(np.uint8) * 255, "rembg"
        except Exception as exc:  # noqa: BLE001 - missing package or model download failure
            log.warning("rembg unavailable (%s); falling back to GrabCut", exc)

    # GrabCut fallback: generous probable-foreground rectangle + border background.
    mask = np.zeros((height, width), np.uint8)
    bgd, fgd, pr_bgd, pr_fgd = cv2.GC_BGD, cv2.GC_FGD, cv2.GC_PR_BGD, cv2.GC_PR_FGD
    mask[:] = pr_bgd
    margin_x, margin_y = max(2, width // 40), max(2, height // 40)
    mask[margin_y : height - margin_y, margin_x : width - margin_x] = pr_fgd
    border = max(2, min(width, height) // 60)
    mask[:border, :] = bgd
    mask[-border:, :] = bgd
    mask[:, :border] = bgd
    mask[:, -border:] = bgd
    rect = (margin_x, margin_y, max(1, width - 2 * margin_x), max(1, height - 2 * margin_y))
    bgd_model = np.zeros((1, 65), np.float64)
    fgd_model = np.zeros((1, 65), np.float64)
    try:
        cv2.grabCut(bgr, mask, rect, bgd_model, fgd_model, 3, cv2.GC_INIT_WITH_MASK)
        foreground = np.isin(mask, [fgd, pr_fgd]).astype(np.uint8)
        # If GrabCut found almost nothing, keep a centre ellipse instead of erasing the pet.
        if foreground.mean() < 0.02:
            raise Stage2Error("GrabCut produced an empty foreground")
        kernel = np.ones((3, 3), np.uint8)
        foreground = cv2.morphologyEx(foreground, cv2.MORPH_CLOSE, kernel, iterations=2)
    except Exception as exc:  # noqa: BLE001
        log.warning("GrabCut failed (%s); keeping the full frame", exc)
        foreground = np.ones((height, width), np.uint8)
        return foreground * 255, "fallback_full_frame"
    return foreground * 255, "grabcut"


def _denoise_foreground(bgr: np.ndarray, alpha: np.ndarray, strength: float) -> np.ndarray:
    if strength <= 0:
        return bgr
    filtered = cv2.bilateralFilter(bgr, d=9, sigmaColor=75, sigmaSpace=75)
    blend = float(np.clip(strength, 0.0, 1.0))
    out = bgr.astype(np.float32) * (1.0 - blend) + filtered.astype(np.float32) * blend
    out = np.clip(out, 0, 255).astype(np.uint8)
    foreground = alpha > 127
    result = bgr.copy()
    result[foreground] = out[foreground]
    return result


def _kmeans_quantize(
    foreground_rgb: np.ndarray,
    k: int,
    *,
    sample_limit: int = 60000,
    seed: int = 20240517,
) -> tuple[np.ndarray, np.ndarray]:
    """Return (labels_for_all_pixels, centers_rgb). Deterministic for a fixed seed."""

    pixels = foreground_rgb.reshape(-1, 3).astype(np.float32)
    if pixels.size == 0:
        raise Stage2Error("image contains no foreground pixels; adjust background removal")

    unique = np.unique(pixels, axis=0)
    k = int(max(2, min(k, len(unique))))

    rng = np.random.default_rng(seed)
    if len(pixels) > sample_limit:
        indices = rng.choice(len(pixels), size=sample_limit, replace=False)
        sample = pixels[indices]
    else:
        sample = pixels

    if len(unique) <= k:
        centers = unique.astype(np.float32)
        labels = np.argmin(
            np.linalg.norm(pixels[:, None, :] - centers[None, :, :], axis=2),
            axis=1,
        )
        return labels.astype(np.int32), centers

    sample_lab = rgb_to_lab(sample).astype(np.float32)
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 40, 0.5)
    # cv2's RNG and kmeans are process-global; serialize the seeded call so two
    # concurrent jobs cannot perturb each other's deterministic clusters.
    with _KMEANS_LOCK:
        cv2.setRNGSeed(seed)
        _, sample_labels, centers_lab = cv2.kmeans(
            sample_lab,
            k,
            None,
            criteria,
            3,
            cv2.KMEANS_PP_CENTERS,
        )
    centers_lab = centers_lab.astype(np.float32)

    # Assign every pixel to its nearest LAB centre (kmeans on sample, assign on all).
    all_lab = rgb_to_lab(pixels).astype(np.float32)
    # chunked distance matrix to keep memory bounded on 1024x1024
    labels = np.empty(len(all_lab), dtype=np.int32)
    chunk = 200_000
    for start in range(0, len(all_lab), chunk):
        block = all_lab[start : start + chunk]
        distances = np.linalg.norm(block[:, None, :] - centers_lab[None, :, :], axis=2)
        labels[start : start + chunk] = np.argmin(distances, axis=1)

    # Convert centres back to RGB by averaging the assigned pixels (stable, exact cluster means).
    centers_rgb = np.zeros((k, 3), dtype=np.float32)
    for index in range(k):
        members = pixels[labels == index]
        if len(members):
            centers_rgb[index] = members.mean(axis=0)
        else:
            centers_rgb[index] = np.array([0, 0, 0], dtype=np.float32)
    return labels, centers_rgb


def _smooth_label_boundaries(
    labels: np.ndarray,
    num_labels: int,
    strength: float,
) -> np.ndarray:
    """Clean 1-2 px anti-aliased fringe slivers on interior foreground label boundaries.

    Preserves the outer foreground alpha mask (background stays -1) and skips when
    denoise_strength <= 0 so synthetic flat inputs stay byte-exact.
    """

    if strength <= 0.05 or num_labels <= 1:
        return labels
    working = labels.astype(np.int32, copy=True)
    foreground = working >= 0
    passes = 2 if strength >= 0.5 else 1
    kernel = np.ones((3, 3), dtype=np.uint8)
    for _ in range(passes):
        # Compute per-label 3x3 neighbour vote counts inside the foreground.
        counts = np.zeros((num_labels, working.shape[0], working.shape[1]), dtype=np.uint8)
        for idx in range(num_labels):
            mask = (working == idx).astype(np.uint8)
            if not mask.any():
                continue
            counts[idx] = cv2.filter2D(mask, cv2.CV_8U, kernel, borderType=cv2.BORDER_CONSTANT)
        # Subtract self from own vote to measure 8-neighbour support.
        own_counts = np.take_along_axis(
            counts, np.clip(working, 0, num_labels - 1)[None, :, :], axis=0
        )[0]
        own_neighbors = np.where(foreground, np.maximum(0, own_counts.astype(np.int16) - 1), 8)
        # Reassign isolated fringe pixels (<= 3 matching 8-neighbours) whose dominant
        # neighbour has clear majority (>= 5 of 9 in 3x3).
        dominant_label = np.argmax(counts, axis=0)
        dominant_count = np.max(counts, axis=0)
        replace_mask = foreground & (own_neighbors <= 3) & (dominant_count >= 5)
        if not replace_mask.any():
            break
        working[replace_mask] = dominant_label[replace_mask]
    return working


def _remove_specks(
    labels: np.ndarray,
    min_region_px: int,
    *,
    passes: int = 8,
) -> tuple[np.ndarray, int]:
    """Reassign connected regions smaller than min_region_px to their neighbour majority."""

    if min_region_px <= 1:
        return labels, 0
    working = labels.astype(np.int32, copy=True)
    kernel = np.ones((3, 3), np.uint8)
    removed = 0
    for _ in range(passes):
        changed = False
        for label in np.unique(working):
            mask = (working == label).astype(np.uint8)
            count, components, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
            if count <= 1:
                continue
            height, width = working.shape
            for component in range(1, count):
                area = int(stats[component, cv2.CC_STAT_AREA])
                if area >= min_region_px:
                    continue
                bx = int(stats[component, cv2.CC_STAT_LEFT])
                by = int(stats[component, cv2.CC_STAT_TOP])
                bw = int(stats[component, cv2.CC_STAT_WIDTH])
                bh = int(stats[component, cv2.CC_STAT_HEIGHT])
                x0 = max(0, bx - 1)
                y0 = max(0, by - 1)
                x1 = min(width, bx + bw + 1)
                y1 = min(height, by + bh + 1)
                sub_comp = (components[y0:y1, x0:x1] == component).astype(np.uint8)
                ring = cv2.dilate(sub_comp, kernel, iterations=1) - sub_comp
                sub_work = working[y0:y1, x0:x1]
                neighbour_labels = sub_work[(ring > 0) & (sub_work != label)]
                if neighbour_labels.size:
                    values, counts = np.unique(neighbour_labels, return_counts=True)
                    target = int(values[int(np.argmax(counts))])
                else:
                    flat = working[working != label]
                    if flat.size == 0:
                        continue
                    values, counts = np.unique(flat, return_counts=True)
                    target = int(values[int(np.argmax(counts))])
                sub_work[sub_comp > 0] = target
                removed += 1
                changed = True
        if not changed:
            break
    return working, removed


def _render_clean_png(labels: np.ndarray, colors: list[dict[str, Any]], alpha: np.ndarray) -> np.ndarray:
    height, width = labels.shape
    rgba = np.zeros((height, width, 4), dtype=np.uint8)
    for index, entry in enumerate(colors):
        mask = labels == index
        rgba[mask, 0] = entry["rgb"][0]
        rgba[mask, 1] = entry["rgb"][1]
        rgba[mask, 2] = entry["rgb"][2]
        rgba[mask, 3] = 255
    # Ensure background is fully transparent even where alpha had soft edges.
    rgba[alpha <= 127] = 0
    return rgba


def quantize_image(
    *,
    source_path: Path,
    output_path: Path,
    config: ProjectConfig,
    working_size: int = 1024,
) -> QuantizeResult:
    """Run the full deterministic Stage 2 pipeline and write stage2_clean.png."""

    from PIL import Image as PILImage

    PILImage.MAX_IMAGE_PIXELS = 60_000_000
    try:
        with PILImage.open(source_path) as pil:
            pil = pil.convert("RGB")
            array = np.array(pil)
    except Exception as exc:  # noqa: BLE001
        raise Stage2Error(f"cannot read stage input {source_path}: {exc}") from exc

    bgr = cv2.cvtColor(array, cv2.COLOR_RGB2BGR)
    bgr = _resize(bgr, working_size)
    height, width = bgr.shape[:2]

    alpha, bg_mode_used = _remove_background(bgr, config.bg_removal)
    foreground = alpha > 127
    if int(foreground.sum()) < 64:
        raise Stage2Error(
            "background removal erased almost the whole image; try bg_removal='none', "
            "a cleaner white-background artwork, or bg_removal='rembg'"
        )

    denoised = _denoise_foreground(bgr, alpha, config.denoise_strength)
    rgb = cv2.cvtColor(denoised, cv2.COLOR_BGR2RGB)
    foreground_rgb = rgb[foreground]

    visual: dict[str, Any] | None = None
    plan = config.thread_plan or {}
    plan_palette = plan.get("palette") or []
    if plan_palette:
        # Plan-first: the artwork was generated against this exact palette, so we
        # snap to the planned threads directly (no free K-Means dimensionality drop).
        from app.pipeline.auto_plan import visual_check

        visual = visual_check(rgb, alpha, plan_palette)
        centers = np.array([rec["rgb"] for rec in plan_palette], dtype=np.float64)
        plan_lab = rgb_to_lab(centers).astype(np.float32)
        all_lab = rgb_to_lab(foreground_rgb).astype(np.float32)
        labels_flat = np.empty(len(all_lab), dtype=np.int32)
        chunk = 200_000
        for start in range(0, len(all_lab), chunk):
            block = all_lab[start : start + chunk]
            d = np.linalg.norm(block[:, None, :] - plan_lab[None, :, :], axis=2)
            labels_flat[start : start + chunk] = d.argmin(axis=1)
    else:
        labels_flat, centers = _kmeans_quantize(foreground_rgb, config.max_colors)
    labels = np.full((height, width), -1, dtype=np.int32)
    labels[foreground] = labels_flat.reshape(-1)

    # Smooth 1-2 px anti-aliased boundary fringes before speck merging so jagged
    # transitions between two tones do not turn into dozens of tiny sliver islands.
    labels = _smooth_label_boundaries(labels, len(centers), config.denoise_strength)

    # Remove specks before and after thread snapping (snapping can merge but never
    # create new isolated regions, the second pass is cheap insurance).
    labels, removed = _remove_specks(labels, config.min_region_px)

    alpha_clean = np.where(labels >= 0, 255, 0).astype(np.uint8)
    final_labels, colors, foreground_pixels = _labels_to_colors_multi(
        labels, centers, alpha_clean, config.thread_brand
    )
    final_labels, removed_after = _remove_specks(final_labels, config.min_region_px)
    removed += removed_after
    # After the second cleanup the palette index space may have lost a colour entirely.
    present = set(int(v) for v in np.unique(final_labels) if v >= 0)
    colors = [entry for index, entry in enumerate(colors) if index in present]
    # Remap surviving indices compactly.
    remap = {old: new for new, old in enumerate(sorted(present))}
    compact = np.full_like(final_labels, -1)
    for old, new in remap.items():
        compact[final_labels == old] = new
    final_labels = compact
    final_counts = np.bincount(final_labels[final_labels >= 0], minlength=len(colors))
    total_foreground = int(final_counts.sum())
    for index, entry in enumerate(colors):
        count = int(final_counts[index]) if index < len(final_counts) else 0
        entry["pixel_count"] = count
        entry["area_pct"] = round(100.0 * count / max(1, total_foreground), 2)

    alpha_final = np.where(final_labels >= 0, 255, 0).astype(np.uint8)
    rgba = _render_clean_png(final_labels, colors, alpha_final)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(rgba, mode="RGBA").save(output_path, format="PNG", optimize=True)

    total_pixels = height * width
    result = QuantizeResult(
        clean_path=output_path,
        width=width,
        height=height,
        foreground_ratio=round(float(alpha_final.mean()) / 255.0, 4),
        colors=colors,
        specks_removed=removed,
        bg_mode_used=bg_mode_used,
        cluster_count=len(colors),
        palette_source=config.thread_brand,
        visual_check=visual,
    )
    log.info(
        "stage2: %sx%s fg=%.2f colors=%s specks_removed=%s bg=%s",
        width,
        height,
        result.foreground_ratio,
        len(colors),
        removed,
        bg_mode_used,
    )
    return result


def _labels_to_colors_multi(
    labels: np.ndarray,
    centers: np.ndarray,
    alpha: np.ndarray,
    thread_brand: str,
) -> tuple[np.ndarray, list[dict[str, Any]], int]:
    """Snap cluster colours, merge duplicates, return compact label space + palette."""

    cluster_rgb = centers.astype(np.uint8)
    if thread_brand and thread_brand != "none":
        snapped = snap_palette([tuple(int(v) for v in rgb) for rgb in cluster_rgb], thread_brand)
        final_rgb = np.array([entry["rgb"] for entry in snapped], dtype=np.uint8)
    else:
        snapped = []
        final_rgb = cluster_rgb

    unique_colors, merged = np.unique(final_rgb, axis=0, return_inverse=True)
    label_to_unique = merged.reshape(-1)

    # Rebuild labels over the whole image, preserving background -1.
    mapped = np.full(labels.shape, -1, dtype=np.int32)
    for cluster_index in range(len(final_rgb)):
        mapped[labels == cluster_index] = int(label_to_unique[cluster_index])

    counts = np.bincount(mapped[mapped >= 0], minlength=len(unique_colors))
    total = int((mapped >= 0).sum())

    colors: list[dict[str, Any]] = []
    for index, rgb in enumerate(unique_colors):
        rgb_tuple = tuple(int(v) for v in rgb)
        # Recover weighted pre-snap cluster colour & true CIELAB distance for reporting.
        member_clusters = [c_idx for c_idx in range(len(final_rgb)) if int(label_to_unique[c_idx]) == index]
        if member_clusters:
            weights = np.array([max(1, int((labels == c_idx).sum())) for c_idx in member_clusters], dtype=np.float64)
            orig_rgb = np.average(centers[member_clusters], axis=0, weights=weights)
            orig_tuple = tuple(int(round(v)) for v in orig_rgb)
            cluster_hex = rgb_to_hex(orig_tuple)
            true_lab_dist = float(np.linalg.norm(rgb_to_lab(orig_tuple) - rgb_to_lab(rgb_tuple)))
        else:
            cluster_hex = rgb_to_hex(rgb_tuple)
            true_lab_dist = 0.0
        match = nearest_thread(rgb_tuple, thread_brand) if thread_brand and thread_brand != "none" else None
        colors.append(
            {
                "cluster_hex": cluster_hex,
                "thread_code": match["code"] if match else None,
                "thread_name": match["name"] if match else None,
                "thread_hex": match["hex"] if match else cluster_hex,
                "rgb": rgb_tuple,
                "area_pct": round(100.0 * float(counts[index]) / max(1, total), 2),
                "lab_distance": round(true_lab_dist, 2) if match else 0.0,
                "pixel_count": int(counts[index]),
            }
        )
    return mapped, colors, total
