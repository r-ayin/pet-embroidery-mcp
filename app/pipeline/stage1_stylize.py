"""Stage 1 - AI stylization with curated prompts and conversational refinement."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.models import ProjectConfig
from app.prompts.presets import compose_prompt
from app.providers import resolve_provider
from app.providers.base import StylizeRequest

log = logging.getLogger(__name__)


class Stage1Error(RuntimeError):
    pass


@dataclass
class Stage1Result:
    art_path: Path
    provider: str
    model: str
    prompt: str
    edit_mode: str
    meta: dict[str, Any] = field(default_factory=dict)


def run_stage1(
    *,
    config: ProjectConfig,
    raw_image_path: Path,
    output_path: Path,
    settings: Any,
    style_ref_path: Path | None = None,
    previous_art_path: Path | None = None,
) -> Stage1Result:
    """Generate the stylized artwork. Blocking; the orchestrator runs it in a thread."""

    if config.generation_mode == "direct_posterize":
        raise Stage1Error("direct_posterize does not run Stage 1")

    provider = resolve_provider(config.provider, settings)
    prompt = compose_prompt(
        preset=config.style_preset,
        custom_prompt=config.custom_prompt,
        prompt_delta=config.prompt_delta,
        edit_mode=config.edit_mode,
        thread_plan=config.thread_plan,
    )

    raw_bytes = raw_image_path.read_bytes()
    reference_images: list[bytes] = []
    if config.edit_mode == "refine_previous" and previous_art_path and previous_art_path.exists():
        reference_images.append(previous_art_path.read_bytes())
    if style_ref_path and style_ref_path.exists():
        reference_images.append(style_ref_path.read_bytes())

    request = StylizeRequest(
        prompt=prompt,
        image_bytes=raw_bytes,
        reference_images=reference_images,
        style_preset=config.style_preset,
        prompt_delta=config.prompt_delta,
        edit_mode=config.edit_mode,
        size=int(getattr(settings, "working_size", 1024) or 1024),
        options=config.model_dump(),
    )
    log.info("stage1: provider=%s preset=%s edit_mode=%s", provider.id, config.style_preset, config.edit_mode)
    result = provider.generate(request)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(result.image_bytes)
    prompt_path = output_path.with_name(output_path.stem + "_prompt.txt")
    prompt_path.write_text(prompt, encoding="utf-8")

    meta = {
        "provider": provider.id,
        "model": provider.model,
        "preset": config.style_preset,
        "edit_mode": config.edit_mode,
        "prompt_path": str(prompt_path),
        **result.meta,
    }
    return Stage1Result(
        art_path=output_path,
        provider=provider.id,
        model=provider.model,
        prompt=prompt,
        edit_mode=config.edit_mode,
        meta=meta,
    )
