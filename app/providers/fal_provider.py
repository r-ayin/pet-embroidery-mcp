"""fal.ai provider (FLUX Kontext image editing via fal-client)."""

from __future__ import annotations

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


class FalProvider(ImageProvider):
    id = "fal"

    def __init__(self, settings: Any):
        super().__init__(settings)
        self.model = settings.fal_model

    def is_configured(self) -> bool:
        return bool((getattr(self.settings, "fal_key", "") or "").strip())

    def generate(self, request: StylizeRequest) -> StylizeResult:
        if not self.is_configured():
            raise ProviderUnavailable("FAL_KEY is not set")
        try:
            import fal_client
            import httpx
        except ImportError as exc:
            raise ProviderUnavailable(
                "fal-client is not installed. Install the optional extra: pip install 'pet-embroidery-mcp[ai]'"
            ) from exc

        try:
            urls = [fal_client.upload(data, "image/png") for data in request.all_images]
            arguments: dict[str, Any] = {"prompt": request.prompt}
            if urls:
                arguments["image_url"] = urls[0]
            if len(urls) > 1:
                arguments["image_urls"] = urls
            result = fal_client.subscribe(self.model, arguments=arguments)
            images = (result or {}).get("images") or []
            if not images:
                raise ProviderError("fal returned no images")
            image_url = images[0].get("url") or images[0].get("image_url")
            if not image_url:
                raise ProviderError("fal image entry has no URL")
            fetched = httpx.get(image_url, timeout=60.0, follow_redirects=True)
            fetched.raise_for_status()
        except ProviderError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ProviderError(f"fal.ai generation failed: {exc}") from exc

        png, width, height = self.normalise_png(fetched.content, request.size)
        return StylizeResult(
            image_bytes=png,
            provider=self.id,
            model=self.model,
            mime="image/png",
            meta={"width": width, "height": height},
            prompt=request.prompt,
        )
