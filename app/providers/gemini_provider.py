"""Google Gemini image generation / editing provider (google-genai SDK)."""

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


class GeminiProvider(ImageProvider):
    id = "gemini"

    def __init__(self, settings: Any):
        super().__init__(settings)
        self.model = settings.gemini_image_model

    def is_configured(self) -> bool:
        return bool(getattr(self.settings, "gemini_api_key", "").strip())

    def generate(self, request: StylizeRequest) -> StylizeResult:
        if not self.is_configured():
            raise ProviderUnavailable("GEMINI_API_KEY is not set")
        try:
            from google import genai
            from google.genai import types
        except ImportError as exc:
            raise ProviderUnavailable(
                "google-genai is not installed. Install the optional extra: pip install 'pet-embroidery-mcp[ai]'"
            ) from exc

        try:
            client = genai.Client(api_key=self.settings.gemini_api_key)
            contents: list[Any] = [request.prompt]
            for image_bytes in request.all_images:
                contents.append(types.Part.from_bytes(data=image_bytes, mime_type="image/png"))
            response = client.models.generate_content(
                model=self.model,
                contents=contents,
                config=types.GenerateContentConfig(response_modalities=["IMAGE", "TEXT"]),
            )
        except Exception as exc:  # noqa: BLE001 - SDK raises many concrete types
            raise ProviderError(f"Gemini image generation failed: {exc}") from exc

        candidates = getattr(response, "candidates", None) or []
        for candidate in candidates:
            content = getattr(candidate, "content", None)
            for part in getattr(content, "parts", None) or []:
                inline = getattr(part, "inline_data", None) or getattr(part, "inlineData", None)
                data = getattr(inline, "data", None) if inline else None
                if data:
                    mime = getattr(inline, "mime_type", None) or "image/png"
                    png, width, height = self.normalise_png(data, request.size)
                    return StylizeResult(
                        image_bytes=png,
                        provider=self.id,
                        model=self.model,
                        mime="image/png",
                        meta={"width": width, "height": height, "source_mime": mime},
                        prompt=request.prompt,
                    )
        feedback = getattr(response, "text", "") or "no image part returned"
        raise ProviderError(f"Gemini returned no image: {feedback[:400]}")
