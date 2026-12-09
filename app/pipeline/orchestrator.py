"""Incremental 3-stage DAG planner and executor.

The planner is the heart of conversational iteration. It compares the parent
revision config with the new one and returns the minimum set of stages:

    direct_posterize          -> Stage 2 -> 3 (Stage 1 is never called)
    Stage 1 fields changed    -> Stage 1 -> 2 -> 3
    Stage 2 fields changed    -> Stage 2 -> 3 (reuse stage1_art.png)
    Stage 3 fields changed    -> Stage 3 only (reuse stage2_clean.png)
    nothing changed           -> Stage 3 only (refresh the export)

Every executed stage is recorded, and reused stages are reported back so the
assistant can tell the user exactly what was recomputed and what was not.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal

from app.models import (
    STAGE1_FIELDS,
    STAGE2_FIELDS,
    STAGE3_FIELDS,
    ProjectConfig,
    StagePlan,
    diff_configs,
)
from app.pipeline.stage1_stylize import run_stage1
from app.pipeline.stage2_quantize import quantize_image
from app.pipeline.stage3_digitize import DigitizeResult, digitize

log = logging.getLogger(__name__)

FORCE_STAGE_ALIASES = {
    "auto": "auto",
    "": "auto",
    "stage1": "stage1",
    "1": "stage1",
    "stage2": "stage2",
    "2": "stage2",
    "stage3": "stage3",
    "3": "stage3",
}


class PlanningError(ValueError):
    pass


def diff_and_plan_stages(
    parent_config: ProjectConfig | None,
    new_config: ProjectConfig,
    force_stage_from: str = "auto",
) -> StagePlan:
    """Return the minimal ordered list of stages to execute for a revision."""

    force = FORCE_STAGE_ALIASES.get(str(force_stage_from or "auto").strip().lower())
    if force is None:
        raise PlanningError(
            f"force_stage_from must be one of {sorted(set(FORCE_STAGE_ALIASES.values()))}, got {force_stage_from!r}"
        )
    if parent_config is None:
        if new_config.generation_mode == "direct_posterize":
            return StagePlan(
                stages=["stage2", "stage3"],
                reasons=["Initial project uses direct_posterize: AI Stage 1 is skipped by design."],
            )
        return StagePlan(
            stages=["stage1", "stage2", "stage3"],
            reasons=["Initial project: stylize, quantize, digitize."],
        )

    changed = diff_configs(parent_config, new_config)
    changed_names = set(changed)

    if force != "auto":
        if force == "stage1":
            stages: list[Literal["stage1", "stage2", "stage3"]] = ["stage1", "stage2", "stage3"]
        elif force == "stage2":
            stages = ["stage2", "stage3"]
        else:
            stages = ["stage3"]
        reasons = [f"force_stage_from={force} requested by the caller."]
        return StagePlan(
            stages=stages,
            reasons=reasons,
            changed_fields=changed,
            force_stage_from=force,
        )

    if new_config.generation_mode == "direct_posterize":
        only_stage3 = changed_names and changed_names <= set(STAGE3_FIELDS)
        if parent_config.generation_mode == "direct_posterize" and (only_stage3 or not changed_names):
            return StagePlan(
                stages=["stage3"],
                reasons=["Direct posterize: Stage 1 and Stage 2 artefacts are reusable; only digitization reruns."],
                changed_fields=changed,
            )
        return StagePlan(
            stages=["stage2", "stage3"],
            reasons=[
                "direct_posterize: Stage 1 skipped entirely; background removal + quantization rerun from the raw photo."
            ],
            changed_fields=changed,
        )

    if changed_names & set(STAGE1_FIELDS):
        names = ", ".join(sorted(changed_names & set(STAGE1_FIELDS)))
        return StagePlan(
            stages=["stage1", "stage2", "stage3"],
            reasons=[f"Stage 1 inputs changed ({names}); downstream stages rerun for consistency."],
            changed_fields=changed,
        )
    if changed_names & set(STAGE2_FIELDS):
        names = ", ".join(sorted(changed_names & set(STAGE2_FIELDS)))
        return StagePlan(
            stages=["stage2", "stage3"],
            reasons=[f"Stage 2 inputs changed ({names}); stage1_art.png is reused."],
            changed_fields=changed,
        )
    if changed_names & set(STAGE3_FIELDS):
        names = ", ".join(sorted(changed_names & set(STAGE3_FIELDS)))
        return StagePlan(
            stages=["stage3"],
            reasons=[f"Only stitch settings changed ({names}); stage2_clean.png is reused."],
            changed_fields=changed,
        )
    return StagePlan(
        stages=["stage3"],
        reasons=["No configuration changed; re-digitized to refresh outputs (Stage 1/2 reused)."],
        changed_fields=changed,
    )


@dataclass
class PipelineOutput:
    stages_executed: list[str]
    stage1_art_path: str | None
    stage2_clean_path: str
    palette: list[dict[str, Any]]
    digitize: DigitizeResult
    reused_stages: list[str] = field(default_factory=list)
    reused_from_revision_id: str | None = None


ProgressCallback = Callable[[int, str, str], None]


async def run_pipeline(
    *,
    service: Any,
    project: dict[str, Any],
    revision: dict[str, Any],
    parent: dict[str, Any] | None,
    plan: StagePlan,
    progress: ProgressCallback | None = None,
) -> PipelineOutput:
    """Execute the planned stages asynchronously, updating the revision as it goes."""

    def report(percent: int, stage: str, message: str) -> None:
        if progress:
            progress(percent, stage, message)

    config = ProjectConfig(**revision["config"])
    settings = service.settings
    db = service.db
    project_id = project["id"]
    revision_id = revision["id"]
    revision_dir = service.revision_dir(project_id, revision_id)
    revision_dir.mkdir(parents=True, exist_ok=True)

    planned = set(plan.stages)
    reused: list[str] = []
    reused_from = parent["id"] if parent else None

    # -- resolve raw photo -------------------------------------------------
    base_asset = db.get_asset(project["base_asset_id"]) if project.get("base_asset_id") else None
    if not base_asset:
        raise RuntimeError("project has no base photo asset")
    raw_path = service.abs_path(base_asset["rel_path"])

    style_ref_path: Path | None = None
    if config.style_ref_asset_id:
        ref_asset = db.get_asset(config.style_ref_asset_id)
        if not ref_asset:
            raise RuntimeError(f"style reference asset {config.style_ref_asset_id} not found")
        style_ref_path = service.abs_path(ref_asset["rel_path"])

    # -- stage 0: automatic plan (plan-first mode) --------------------------
    visual: dict[str, Any] | None = None
    if config.generation_mode == "ai_planned" and ("stage1" in planned or not config.thread_plan):
        from app.pipeline.auto_plan import recommend_plan

        report(3, "stage0", "正在分析原图并自动推荐线色/针法…")
        plan = await asyncio.to_thread(
            recommend_plan,
            raw_path.read_bytes(),
            thread_brand=config.thread_brand,
            style_preset=config.style_preset,
            working_size=settings.working_size,
        )
        updates: dict[str, Any] = {"thread_plan": plan}
        if config.auto_recommend:
            updates.update(
                max_colors=plan["max_colors"],
                stitch_style=plan["stitch_style"],
                outline_mode=plan["outline_mode"],
                region_overrides=plan["region_overrides"],
            )
        config = ProjectConfig.model_validate({**config.model_dump(), **updates})
        db.update_revision(project_id, revision_id, config_json=service.dumps(config.model_dump()))
        log.info("revision %s stage0 plan: %s colours, rationale=%s", revision_id, plan["max_colors"], plan["rationale"])

    # -- stage 1 -----------------------------------------------------------
    if "stage1" in planned:
        if config.generation_mode == "direct_posterize":
            raise RuntimeError("planner error: direct_posterize must never execute Stage 1")
        report(8, "stage1", "正在用刺绣提示词预设风格化照片…")
        previous_art = None
        if (
            parent
            and config.edit_mode == "refine_previous"
            and parent.get("stage1_art_path")
            and service.abs_path(parent["stage1_art_path"]).exists()
        ):
            previous_art = service.abs_path(parent["stage1_art_path"])
        stage1_output = revision_dir / "stage1_art.png"
        stage1_result = await asyncio.to_thread(
            run_stage1,
            config=config,
            raw_image_path=raw_path,
            output_path=stage1_output,
            settings=settings,
            style_ref_path=style_ref_path,
            previous_art_path=previous_art,
        )
        stage1_rel = service.rel_path(stage1_output)
        db.update_revision(
            project_id,
            revision_id,
            status="running",
            stage1_art_path=stage1_rel,
        )
        log.info("revision %s stage1 complete via %s", revision_id, stage1_result.provider)
    else:
        if config.generation_mode == "direct_posterize":
            # Switching an AI revision to direct posterize: the parent's AI artwork is
            # irrelevant, and Stage 2 quantizes the raw photo instead.
            stage1_rel = None
        else:
            stage1_rel = parent.get("stage1_art_path") if parent else None
            if stage1_rel:
                reused.append("stage1")

    # -- stage 2 -----------------------------------------------------------
    if "stage2" in planned:
        if config.generation_mode == "direct_posterize":
            stage2_input = raw_path
        else:
            if not stage1_rel:
                raise RuntimeError("Stage 2 needs stage1 artwork but none is available")
            stage2_input = service.abs_path(stage1_rel)
        report(38, "stage2", "正在抠背景并在 CIELAB 空间量化颜色…")
        stage2_output = revision_dir / "stage2_clean.png"
        quantized = await asyncio.to_thread(
            quantize_image,
            source_path=stage2_input,
            output_path=stage2_output,
            config=config,
            working_size=settings.working_size,
        )
        stage2_rel = service.rel_path(stage2_output)
        palette = quantized.colors
        visual = quantized.visual_check
        if visual is not None and not visual.get("passed", False):
            # Visual gate: reject off-palette / dirty-background art BEFORE digitizing.
            raise RuntimeError(
                "视觉校验未通过，已阻止出稿：" + "; ".join(visual.get("warnings") or ["unknown"])
            )
        db.update_revision(
            project_id,
            revision_id,
            status="running",
            stage2_clean_path=stage2_rel,
            thread_palette_json=service.dumps(palette),
        )
        log.info("revision %s stage2 complete (%s colours)", revision_id, len(palette))
    else:
        if not parent or not parent.get("stage2_clean_path"):
            raise RuntimeError("Stage 3 needs a quantized image but no parent revision provides one")
        stage2_rel = parent["stage2_clean_path"]
        palette = parent.get("thread_palette") or []
        visual = (parent.get("linter") or {}).get("visual_check")
        reused.append("stage2")

    # -- stage 3 -----------------------------------------------------------
    report(66, "stage3", "正在用 ZigZag（或 pyembroidery 兜底）数字化…")
    stage2_abs = service.abs_path(stage2_rel)
    if not stage2_abs.exists():
        raise RuntimeError(f"quantized image missing on disk: {stage2_abs}")
    digitized = await asyncio.to_thread(
        digitize,
        clean_png=stage2_abs,
        output_dir=revision_dir,
        config=config,
        settings=settings,
        palette=palette,
        formats=[config.output_format],
        project_id=project_id,
        revision_id=revision_id,
    )

    if visual is not None:
        digitized.linter.visual_check = visual
        digitized.linter.passed = bool(digitized.linter.passed and visual.get("passed", False))

    stitch_paths = {fmt: service.rel_path(path) for fmt, path in digitized.stitch_paths.items()}
    report(94, "stage3", "正在渲染针迹预览、质检报告和工单…")

    if "stage3" not in planned:
        reused.append("stage3")
    return PipelineOutput(
        stages_executed=list(plan.stages),
        stage1_art_path=stage1_rel,
        stage2_clean_path=stage2_rel,
        palette=palette,
        digitize=digitized,
        reused_stages=reused,
        reused_from_revision_id=reused_from if reused else None,
    )


def summarize_reused(plan: StagePlan, output: PipelineOutput | None = None) -> list[str]:
    executed = set((output.stages_executed if output else plan.stages))
    return [stage for stage in ("stage1", "stage2", "stage3") if stage not in executed]
