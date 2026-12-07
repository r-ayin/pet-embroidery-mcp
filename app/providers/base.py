"""Provider abstraction: one narrow interface, four interchangeable strategies."""

from __future__ import annotations

import io
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from PIL import Image

log = logging.getLogger(__name__)


class ProviderError(RuntimeError):
    """Raised when an image provider cannot produce artwork."""


class ProviderUnavailable(ProviderError):
    """Raised when a provider is known but not configured / installed."""


@dataclass
class StylizeRequest:
    prompt: str
    image_bytes: bytes | None = None
    reference_images: list[bytes] = field(default_factory=list)
    style_preset: str = "flat_patch"
    prompt_delta: str = ""
    edit_mode: str = "from_raw"
    size: int = 1024
    options: dict[str, Any] = field(default_factory=dict)

    @property
    def all_images(self) -> list[bytes]:
        images: list[bytes] = []
        if self.image_bytes:
            images.append(self.image_bytes)
        images.extend(self.reference_images)
        return images


@dataclass
class StylizeResult:
    image_bytes: bytes
    provider: str
    model: str
    mime: str = "image/png"
    meta: dict[str, Any] = field(default_factory=dict)
    prompt: str = ""


class ImageProvider(ABC):
    """A strategy that turns a pet photo + prompt into an embroidery-safe illustration."""

    id: str = "base"
    model: str = ""

    def __init__(self, settings: Any | None = None):
        self.settings = settings

    @abstractmethod
    def is_configured(self) -> bool:
        """True when credentials + optional SDK are present."""

    @abstractmethod
    def generate(self, request: StylizeRequest) -> StylizeResult:
        """Return PNG bytes. Synchronous; callers run it in a worker thread."""

    # ------------------------------------------------------------------ utils
    @staticmethod
    def normalise_png(data: bytes, size: int = 1024) -> tuple[bytes, int, int]:
        """Decode arbitrary provider output and re-encode a bounded PNG."""

        try:
            with Image.open(io.BytesIO(data)) as image:
                if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
                    rgba = image.convert("RGBA")
                    canvas = Image.new("RGB", rgba.size, "#FFFFFF")
                    canvas.paste(rgba, mask=rgba.split()[-1])
                    image = canvas
                else:
                    image = image.convert("RGB")
                width, height = image.size
                if max(width, height) > size:
                    ratio = size / float(max(width, height))
                    image = image.resize(
                        (max(1, round(width * ratio)), max(1, round(height * ratio))),
                        Image.Resampling.LANCZOS,
                    )
                out = io.BytesIO()
                image.save(out, format="PNG", optimize=True)
                return out.getvalue(), image.width, image.height
        except Exception as exc:  # noqa: BLE001 - provider payloads are untrusted
            raise ProviderError(f"provider returned an unreadable image: {exc}") from exc


class MockProviderDelayMixin:
    def _maybe_delay(self) -> None:
        delay = float(getattr(self.settings, "mock_provider_delay_s", 0.0) or 0.0)
        if delay > 0:
            import time

            time.sleep(min(delay, 5.0))
