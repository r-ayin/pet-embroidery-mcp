"""OpenAI Images API provider (gpt-image-* / images.edit)."""

from __future__ import annotations

import base64
import io
import logging
from typing import Any

from app.providers.base import (
    ImageProvider,
    ProviderError,
    ProviderUnavailable,
    StylizeRequest,
    StylizeResult,
)

log = logging.getLogger(__name__)


class OpenAIProvider(ImageProvider):
    id = "openai"

    def __init__(self, settings: Any):
        super().__init__(settings)
        self.model = settings.openai_image_model

    def is_configured(self) -> bool:
        return bool(getattr(self.settings, "openai_api_key", "").strip())

    def _as_file(self, data: bytes, name: str):
        buffer = io.BytesIO(data)
        buffer.name = name
        return buffer

    def generate(self, request: StylizeRequest) -> StylizeResult:
        if not self.is_configured():
            raise ProviderUnavailable("OPENAI_API_KEY is not set")
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise ProviderUnavailable(
                "openai is not installed. Install the optional extra: pip install 'pet-embroidery-mcp[ai]'"
            ) from exc

        files = [self._as_file(data, f"pet_reference_{index}.png") for index, data in enumerate(request.all_images)]
        if not files:
            raise ProviderError("OpenAI image editing requires at least one reference image")

        size = "1024x1024"
        try:
            client = OpenAI(api_key=self.settings.openai_api_key)
            image_arg: Any = files if len(files) > 1 else files[0]
            response = client.images.edit(
                model=self.model,
                image=image_arg,
                prompt=request.prompt,
                size=size,
            )
        except Exception as exc:  # noqa: BLE001
            raise ProviderError(f"OpenAI image edit failed: {exc}") from exc

        items = getattr(response, "data", None) or []
        if not items:
            raise ProviderError("OpenAI returned an empty image list")
        item = items[0]
        payload: bytes | None = None
        if getattr(item, "b64_json", None):
            payload = base64.b64decode(item.b64_json)
        elif getattr(item, "url", None):
            import httpx

            fetched = httpx.get(item.url, timeout=60.0)
            fetched.raise_for_status()
            payload = fetched.content
        if not payload:
            raise ProviderError("OpenAI response contained neither b64_json nor url")

        png, width, height = self.normalise_png(payload, request.size)
        return StylizeResult(
            image_bytes=png,
            provider=self.id,
            model=self.model,
            mime="image/png",
            meta={"width": width, "height": height},
            prompt=request.prompt,
        )
