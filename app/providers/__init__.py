"""Provider registry.

Resolution order for provider="auto": lk888 -> gemini -> openai -> fal.
There is deliberately no offline fallback: without at least one configured image
provider the service refuses to start, so a missing key can never silently produce
different artwork.
"""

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
from app.providers.fal_provider import FalProvider
from app.providers.gemini_provider import GeminiProvider
from app.providers.lk888_provider import Lk888Provider
from app.providers.openai_provider import OpenAIProvider

log = logging.getLogger(__name__)

PROVIDER_CLASSES: dict[str, type[ImageProvider]] = {
    "lk888": Lk888Provider,
    "gemini": GeminiProvider,
    "openai": OpenAIProvider,
    "fal": FalProvider,
}


def configured_provider_ids(settings: Any) -> list[str]:
    """Return configured provider ids in the same order used by auto."""

    return [provider_id for provider_id, cls in PROVIDER_CLASSES.items() if cls(settings).is_configured()]


def require_image_provider(settings: Any) -> list[str]:
    """Refuse to start without an image provider. No offline fallback."""

    configured = configured_provider_ids(settings)
    if not configured:
        raise ProviderUnavailable(
            "No image provider configured. Set LK888_API_KEY, GEMINI_API_KEY, "
            "OPENAI_API_KEY or FAL_KEY in the project .env, then restart. "
            "This server does not run without an image provider."
        )
    return configured


def provider_status(settings: Any) -> list[dict[str, Any]]:
    rows = []
    for provider_id, cls in PROVIDER_CLASSES.items():
        provider = cls(settings)
        rows.append(
            {
                "id": provider_id,
                "available": bool(provider.is_configured()),
                "configured": bool(provider.is_configured()),
                "model": provider.model,
                "note": (
                    "已就绪"
                    if provider.is_configured()
                    else "缺少凭证或可选 SDK；配置 Key 后才能启动/使用"
                ),
            }
        )
    return rows


def resolve_provider(name: str, settings: Any) -> ImageProvider:
    requested = (name or "auto").strip().lower()
    if requested == "auto":
        preferred = (getattr(settings, "default_provider", "auto") or "auto").strip().lower()
        if preferred not in ("", "auto") and preferred in PROVIDER_CLASSES:
            provider = PROVIDER_CLASSES[preferred](settings)
            if provider.is_configured():
                return provider
        for provider_id in ("lk888", "gemini", "openai", "fal"):
            provider = PROVIDER_CLASSES[provider_id](settings)
            if provider.is_configured():
                log.info("provider auto-resolved to %s", provider_id)
                return provider
        raise ProviderUnavailable(
            "No image provider configured. Set LK888_API_KEY, GEMINI_API_KEY, "
            "OPENAI_API_KEY or FAL_KEY in the project .env, then restart."
        )
    if requested not in PROVIDER_CLASSES:
        raise ProviderUnavailable(f"unknown provider {requested!r}; choose from {sorted(PROVIDER_CLASSES)}")
    provider = PROVIDER_CLASSES[requested](settings)
    if not provider.is_configured():
        raise ProviderUnavailable(
            f"provider {requested!r} is not configured; set its API key in .env and restart"
        )
    return provider
