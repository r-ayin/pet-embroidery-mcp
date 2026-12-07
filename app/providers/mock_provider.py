"""Deterministic offline provider used for demos and the whole pytest suite.

It draws a flat, posterised pet portrait with Pillow: big solid colour blocks,
thick contour, white background. Same input -> byte-identical output, so tests
and revision-cache assertions stay stable without any API keys.
"""

from __future__ import annotations

import hashlib
import io
import math
from typing import Any

from PIL import Image, ImageDraw

from app.providers.base import (
    ImageProvider,
    MockProviderDelayMixin,
    ProviderError,
    StylizeRequest,
    StylizeResult,
)

COAT_PALETTES: list[dict[str, Any]] = [
    {"name": "ginger tabby", "base": "#E08A3C", "dark": "#B05A22", "light": "#F6C98D", "accent": "#8A4A1A"},
    {"name": "blue gray", "base": "#8E9AA6", "dark": "#5E6A76", "light": "#C9D3DC", "accent": "#47525C"},
    {"name": "tuxedo", "base": "#2F3038", "dark": "#171820", "light": "#F4F1EA", "accent": "#0D0E12"},
    {"name": "chocolate", "base": "#7B5230", "dark": "#4E3220", "light": "#D2AE84", "accent": "#3A2416"},
    {"name": "cream", "base": "#EFD9B8", "dark": "#C6A57E", "light": "#FFF5E3", "accent": "#8C6A48"},
    {"name": "calico", "base": "#F2E3CC", "dark": "#C87830", "light": "#FFFFFF", "accent": "#3A3A3A"},
]
EYE_COLORS = ["#7FA650", "#C9932F", "#4E8B7A", "#8A6A3A"]
ACCENTS = {
    "red": "#C0392B",
    "blue": "#2E6FA8",
    "green": "#2E8B57",
    "pink": "#E58AA0",
    "purple": "#7D4FA0",
    "yellow": "#E8B93B",
    "orange": "#E07A2E",
    "teal": "#2A9D8F",
    "black": "#22252B",
    "white": "#F7F4EC",
}


def _seed_for(request: StylizeRequest) -> int:
    material = "|".join(
        [
            request.style_preset or "",
            request.prompt or "",
            request.prompt_delta or "",
            request.edit_mode or "",
            str(len(request.all_images)),
        ]
    )
    return int(hashlib.sha256(material.encode("utf-8")).hexdigest()[:12], 16)


def _accent_from_text(text: str, fallback: str) -> str:
    lowered = (text or "").lower()
    for key, value in ACCENTS.items():
        if key in lowered:
            return value
    return fallback


class MockProvider(MockProviderDelayMixin, ImageProvider):
    id = "mock"
    model = "deterministic-flat-poster-v1"

    def __init__(self, settings: Any | None = None):
        super().__init__(settings)

    def is_configured(self) -> bool:
        return True

    def generate(self, request: StylizeRequest) -> StylizeResult:
        self._maybe_delay()
        try:
            size = max(256, min(int(request.size or 1024), 2048))
            seed = _seed_for(request)
            coat = COAT_PALETTES[seed % len(COAT_PALETTES)]
            image = Image.new("RGB", (size, size), "#FFFFFF")
            draw = ImageDraw.Draw(image)

            if request.edit_mode == "refine_previous" and request.reference_images:
                base = Image.open(io.BytesIO(request.reference_images[0])).convert("RGB")
                base = ImageOps_fit(base, size)
                image.paste(base, (0, 0))
                draw = ImageDraw.Draw(image)
                self._draw_edit_accent(draw, size, request, coat)
            elif request.style_preset == "minimal_lineart":
                self._draw_lineart(draw, size, seed, request)
            elif request.style_preset == "vintage_badge":
                self._draw_badge(draw, size, seed, coat)
            elif request.style_preset == "kawaii_chibi":
                self._draw_pet(draw, size, seed, coat, kawaii=True)
            elif request.style_preset == "painterly_thread_blocks":
                self._draw_pet(draw, size, seed, coat, kawaii=False, painterly=True)
            else:
                self._draw_pet(draw, size, seed, coat, kawaii=False)

            out = io.BytesIO()
            image.save(out, format="PNG", optimize=True)
            return StylizeResult(
                image_bytes=out.getvalue(),
                provider=self.id,
                model=self.model,
                meta={"seed": seed, "coat": coat["name"], "mode": request.style_preset},
                prompt=request.prompt,
            )
        except ProviderError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ProviderError(f"mock provider failed to synthesize artwork: {exc}") from exc

    # ---------------------------------------------------------------- drawing
    def _draw_lineart(self, draw: ImageDraw.ImageDraw, size: int, seed: int, request: StylizeRequest) -> None:
        cx, cy = size * 0.5, size * 0.54
        head_w, head_h = size * 0.40, size * 0.38
        ink = "#111111"
        width = max(6, size // 110)

        draw.ellipse(
            [cx - head_w, cy - head_h, cx + head_w, cy + head_h],
            outline=ink,
            width=width,
        )
        # ears
        left_ear = [(cx - head_w * 0.92, cy - head_h * 0.55), (cx - head_w * 0.78, cy - head_h * 1.55), (cx - head_w * 0.18, cy - head_h * 0.92)]
        right_ear = [(cx + head_w * 0.92, cy - head_h * 0.55), (cx + head_w * 0.78, cy - head_h * 1.55), (cx + head_w * 0.18, cy - head_h * 0.92)]
        for ear in (left_ear, right_ear):
            draw.line(ear + [ear[0]], fill=ink, width=width, joint="curve")
        # eyes
        eye_y = cy - head_h * 0.12
        draw.arc([cx - head_w * 0.55, eye_y - head_h * 0.14, cx - head_w * 0.18, eye_y + head_h * 0.14], 200, 340, fill=ink, width=width)
        draw.arc([cx + head_w * 0.18, eye_y - head_h * 0.14, cx + head_w * 0.55, eye_y + head_h * 0.14], 200, 340, fill=ink, width=width)
        # nose + mouth
        nose_y = cy + head_h * 0.20
        draw.polygon([(cx - head_w * 0.10, nose_y), (cx + head_w * 0.10, nose_y), (cx, nose_y + head_h * 0.10)], outline=ink, width=width)
        draw.arc([cx - head_w * 0.18, nose_y - head_h * 0.02, cx, nose_y + head_h * 0.24], 10, 90, fill=ink, width=width)
        draw.arc([cx, nose_y - head_h * 0.02, cx + head_w * 0.18, nose_y + head_h * 0.24], 90, 170, fill=ink, width=width)
        # whisker strokes are intentionally thick and few
        for side in (-1, 1):
            for offset in (-0.06, 0.02, 0.10):
                y = nose_y + head_h * offset
                draw.line(
                    [
                        (cx + side * head_w * 0.26, y),
                        (cx + side * head_w * 0.92, y - head_h * 0.06),
                    ],
                    fill=ink,
                    width=max(3, width // 2),
                )
        # chest line
        draw.arc([cx - head_w * 0.55, cy + head_h * 0.55, cx + head_w * 0.55, cy + head_h * 1.25], 200, 340, fill=ink, width=width)

    def _draw_pet(
        self,
        draw: ImageDraw.ImageDraw,
        size: int,
        seed: int,
        coat: dict[str, Any],
        *,
        kawaii: bool = False,
        painterly: bool = False,
    ) -> None:
        ink = "#26221E"
        outline = max(8, size // 90)
        cx = size * 0.5
        head_ratio = 0.52 if kawaii else 0.44
        head_w = size * head_ratio * 0.5
        head_h = size * (head_ratio * 0.46 if not kawaii else 0.40)
        head_cy = size * (0.44 if not kawaii else 0.46)

        body_w = size * (0.46 if kawaii else 0.54)
        body_h = size * 0.40
        body_cy = size * 0.82
        draw.ellipse(
            [cx - body_w / 2, body_cy - body_h / 2, cx + body_w / 2, body_cy + body_h / 2],
            fill=coat["base"],
            outline=ink,
            width=outline,
        )
        # chest patch
        draw.ellipse(
            [cx - body_w * 0.20, body_cy - body_h * 0.40, cx + body_w * 0.20, body_cy + body_h * 0.42],
            fill=coat["light"],
            outline=ink,
            width=max(4, outline // 2),
        )

        ear_spread = head_w * 1.02
        ear_h = head_h * (0.95 if kawaii else 0.88)
        for side in (-1, 1):
            ear = [
                (cx + side * head_w * 0.82, head_cy - head_h * 0.62),
                (cx + side * ear_spread, head_cy - head_h * 0.62 - ear_h),
                (cx + side * head_w * 0.20, head_cy - head_h * 1.02),
            ]
            draw.polygon(ear, fill=coat["dark"], outline=ink)
            inner = [
                (cx + side * head_w * 0.66, head_cy - head_h * 0.74),
                (cx + side * head_w * 0.86, head_cy - head_h * 0.62 - ear_h * 0.55),
                (cx + side * head_w * 0.34, head_cy - head_h * 0.94),
            ]
            draw.polygon(inner, fill=coat["light"])

        draw.ellipse(
            [cx - head_w, head_cy - head_h, cx + head_w, head_cy + head_h],
            fill=coat["base"],
            outline=ink,
            width=outline,
        )
        # forehead stripes / cap markings
        if painterly:
            for index, offset in enumerate((-0.45, -0.15, 0.15, 0.45)):
                tone = coat["light"] if index % 2 == 0 else coat["dark"]
                draw.arc(
                    [cx - head_w * 0.95, head_cy - head_h * 0.95, cx + head_w * 0.95, head_cy + head_h * 0.45],
                    200 + offset * 10,
                    340 + offset * 10,
                    fill=tone,
                    width=max(10, int(head_h * 0.10)),
                )
        else:
            for offset, tone in ((-0.28, coat["dark"]), (0.0, coat["dark"]), (0.28, coat["dark"])):
                x = cx + head_w * offset
                draw.polygon(
                    [
                        (x - head_w * 0.055, head_cy - head_h * 0.92),
                        (x + head_w * 0.055, head_cy - head_h * 0.92),
                        (x + head_w * 0.085, head_cy - head_h * 0.55),
                        (x - head_w * 0.085, head_cy - head_h * 0.55),
                    ],
                    fill=tone,
                )

        # cheeks / muzzle
        muzzle_y = head_cy + head_h * 0.35
        muzzle_w = head_w * 0.72
        draw.ellipse(
            [cx - muzzle_w / 2, muzzle_y - head_h * 0.25, cx + muzzle_w / 2, muzzle_y + head_h * 0.30],
            fill=coat["light"],
            outline=ink,
            width=max(4, outline // 2),
        )

        # eyes
        eye_y = head_cy - head_h * 0.10
        eye_dx = head_w * (0.42 if kawaii else 0.38)
        eye_w = head_w * (0.22 if kawaii else 0.18)
        eye_h = head_h * (0.30 if kawaii else 0.22)
        eye_color = EYE_COLORS[seed % len(EYE_COLORS)]
        for side in (-1, 1):
            box = [
                cx + side * eye_dx - eye_w,
                eye_y - eye_h,
                cx + side * eye_dx + eye_w,
                eye_y + eye_h,
            ]
            draw.ellipse(box, fill=eye_color, outline=ink, width=max(4, outline // 2))
            pupil = [
                cx + side * eye_dx - eye_w * 0.38,
                eye_y - eye_h * 0.62,
                cx + side * eye_dx + eye_w * 0.38,
                eye_y + eye_h * 0.62,
            ]
            draw.ellipse(pupil, fill="#1B1B1B")
            highlight = [
                cx + side * eye_dx - eye_w * 0.24,
                eye_y - eye_h * 0.50,
                cx + side * eye_dx - eye_w * 0.04,
                eye_y - eye_h * 0.18,
            ]
            draw.ellipse(highlight, fill="#FFFFFF")

        # nose
        nose_y = muzzle_y - head_h * 0.02
        nose_w = head_w * 0.16
        draw.polygon(
            [
                (cx - nose_w, nose_y - head_h * 0.04),
                (cx + nose_w, nose_y - head_h * 0.04),
                (cx, nose_y + head_h * 0.10),
            ],
            fill="#3A2A2A",
            outline=ink,
        )
        # mouth
        draw.arc(
            [cx - head_w * 0.22, nose_y + head_h * 0.02, cx, nose_y + head_h * 0.26],
            0,
            90,
            fill=ink,
            width=max(4, outline // 2),
        )
        draw.arc(
            [cx, nose_y + head_h * 0.02, cx + head_w * 0.22, nose_y + head_h * 0.26],
            90,
            180,
            fill=ink,
            width=max(4, outline // 2),
        )
        # collar
        collar_y = head_cy + head_h * 1.02
        collar_color = _accent_from_text(request_text(seed), "#B03A3A")
        draw.rounded_rectangle(
            [cx - head_w * 0.62, collar_y, cx + head_w * 0.62, collar_y + size * 0.045],
            radius=size * 0.02,
            fill=collar_color,
            outline=ink,
            width=max(4, outline // 2),
        )
        draw.ellipse(
            [cx - size * 0.022, collar_y + size * 0.035, cx + size * 0.022, collar_y + size * 0.079],
            fill="#E8C25A",
            outline=ink,
            width=max(3, outline // 3),
        )

    def _draw_badge(self, draw: ImageDraw.ImageDraw, size: int, seed: int, coat: dict[str, Any]) -> None:
        cream = "#F3E4C8"
        ring = "#2F4A3C"
        cx = cy = size * 0.5
        outer = size * 0.44
        draw.ellipse([cx - outer, cy - outer, cx + outer, cy + outer], fill=cream, outline=ring, width=max(10, size // 60))
        draw.ellipse(
            [cx - outer * 0.90, cy - outer * 0.90, cx + outer * 0.90, cy + outer * 0.90],
            outline="#A8502E",
            width=max(5, size // 140),
        )
        # head inside badge
        head_w = size * 0.24
        head_h = size * 0.22
        head_cy = cy + size * 0.02
        for side in (-1, 1):
            ear = [
                (cx + side * head_w * 0.80, head_cy - head_h * 0.55),
                (cx + side * head_w * 1.02, head_cy - head_h * 1.45),
                (cx + side * head_w * 0.18, head_cy - head_h * 0.95),
            ]
            draw.polygon(ear, fill=coat["dark"], outline=ring)
        draw.ellipse(
            [cx - head_w, head_cy - head_h, cx + head_w, head_cy + head_h],
            fill=coat["base"],
            outline=ring,
            width=max(6, size // 100),
        )
        eye_y = head_cy - head_h * 0.12
        for side in (-1, 1):
            draw.ellipse(
                [cx + side * head_w * 0.40 - head_w * 0.16, eye_y - head_h * 0.18,
                 cx + side * head_w * 0.40 + head_w * 0.16, eye_y + head_h * 0.18],
                fill="#2A2A2A",
            )
        draw.polygon(
            [
                (cx - head_w * 0.13, head_cy + head_h * 0.22),
                (cx + head_w * 0.13, head_cy + head_h * 0.22),
                (cx, head_cy + head_h * 0.36),
            ],
            fill="#8A4A3A",
        )
        # large retro shapes (not text)
        for side in (-1, 1):
            draw.pieslice(
                [cx + side * outer * 0.62 - outer * 0.11, cy - outer * 0.10,
                 cx + side * outer * 0.62 + outer * 0.11, cy + outer * 0.12],
                0,
                180,
                fill="#C9873C",
                outline=ring,
            )

    def _draw_edit_accent(
        self,
        draw: ImageDraw.ImageDraw,
        size: int,
        request: StylizeRequest,
        coat: dict[str, Any],
    ) -> None:
        # Re-draw a collar band whose colour comes from the delta text.
        color = _accent_from_text(request.prompt_delta or request.prompt, "#2E6FA8")
        cx = size * 0.5
        y = size * 0.655
        draw.rounded_rectangle(
            [cx - size * 0.20, y, cx + size * 0.20, y + size * 0.05],
            radius=size * 0.02,
            fill=color,
            outline="#26221E",
            width=max(4, size // 200),
        )


def request_text(seed: int) -> str:
    # Collar colour is deterministic but varies per seed; explicit delta wins elsewhere.
    keys = list(ACCENTS)
    return keys[seed % len(keys)]


def ImageOps_fit(image: Image.Image, size: int) -> Image.Image:
    ratio = size / float(max(image.width, image.height))
    resized = image.resize(
        (max(1, round(image.width * ratio)), max(1, round(image.height * ratio))),
        Image.Resampling.LANCZOS,
    )
    canvas = Image.new("RGB", (size, size), "#FFFFFF")
    canvas.paste(resized, ((size - resized.width) // 2, (size - resized.height) // 2))
    return canvas
