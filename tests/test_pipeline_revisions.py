"""Incremental revision engine: cached stages, only-the-changed-stage recompute, branching."""

from __future__ import annotations

from pathlib import Path

import pyembroidery as pe
import pytest

from app.models import ProjectConfig
from app.services import EmbroideryService


def base_config(**overrides) -> ProjectConfig:
    values = dict(
        generation_mode="ai_flat_patch",
        provider="lk888",
        style_preset="flat_patch",
        max_colors=4,
        min_region_px=45,
        thread_brand="brother",
        stitch_style="fill",
        outline_mode="satin_border",
        width_mm=60.0,
        density_mm=0.8,
        pull_comp_mm=0.3,
        hoop_size_mm="150x150",
        output_format="pes",
    )
    values.update(overrides)
    return ProjectConfig(**values)


async def _finish(service: EmbroideryService, queued: dict) -> tuple[dict, dict]:
    job = await service.run_job_now(queued["job_id"])
    assert job is not None
    assert job["status"] == "completed", job["error"]
    revision = service.db.get_revision(queued["project_id"], queued["revision_id"])
    assert revision is not None
    return revision, job


@pytest.mark.asyncio
async def test_incremental_revision_cache_and_branching(service: EmbroideryService, photo_path: Path, monkeypatch):
    started = await service.start_project(image_source=str(photo_path), config=base_config())
    assert started["stages_planned"] == ["stage1", "stage2", "stage3"]
    rev1, job1 = await _finish(service, started)
    project_id = started["project_id"]
    assert rev1["stages_executed"] == ["stage1", "stage2", "stage3"]
    assert rev1["status"] == "completed"
    assert rev1["stage1_art_path"] and rev1["stage2_clean_path"] and rev1["stitch_path"]
    assert job1["progress"] == 100
    assert (service.settings.resolved_data_dir / rev1["stitch_path"]).exists()

    # From revision 2 onward Stage 1 is forbidden: any call means the cache was ignored.
    def _forbidden_stage1(*args, **kwargs):
        raise AssertionError("Stage 1 was called even though only Stage 2 inputs changed")

    monkeypatch.setattr("app.pipeline.orchestrator.run_stage1", _forbidden_stage1)

    queued2 = await service.revise_project(project_id=project_id, base_revision_id="rev_1", overrides={"max_colors": 6, "min_region_px": 60})
    assert queued2["stages_to_run"] == ["stage2", "stage3"]
    assert queued2["stages_reused"] == ["stage1"]
    assert queued2["changed_fields"]["max_colors"] == {"from": 4, "to": 6}
    rev2, job2 = await _finish(service, queued2)
    assert rev2["stages_executed"] == ["stage2", "stage3"]
    assert rev2["reused_stages"] == ["stage1"]
    assert rev2["reused_from_revision_id"] == "rev_1"
    assert rev2["stage1_art_path"] == rev1["stage1_art_path"]
    assert rev2["stage2_clean_path"] != rev1["stage2_clean_path"]
    assert len(rev2["thread_palette"]) <= 6

    # Stage 3 only: the quantized PNG must be byte-identical reuse, not a rerun.
    queued3 = await service.revise_project(
        project_id=project_id,
        base_revision_id="rev_2",
        overrides={"output_format": "dst", "pull_comp_mm": 0.55, "density_mm": 0.55},
    )
    assert queued3["stages_to_run"] == ["stage3"]
    assert queued3["stages_reused"] == ["stage1", "stage2"]
    rev3, job3 = await _finish(service, queued3)
    assert rev3["stages_executed"] == ["stage3"]
    assert rev3["reused_from_revision_id"] == "rev_2"
    assert rev3["stage2_clean_path"] == rev2["stage2_clean_path"]
    assert "dst" in rev3["stitch_paths"]
    dst_path = service.settings.resolved_data_dir / rev3["stitch_paths"]["dst"]
    assert dst_path.exists() and dst_path.stat().st_size > 100
    assert rev3["config"]["output_format"] == "dst"
    pattern = pe.read(str(dst_path))
    assert pattern is not None
    assert sum(1 for stitch in pattern.stitches if stitch[2] == pe.STITCH) > 0

    # Branch from rev_1, not from latest: tree integrity must be preserved.
    queued4 = await service.revise_project(project_id=project_id, base_revision_id="rev_1", overrides={"max_colors": 5})
    assert queued4["parent_revision_id"] == "rev_1"
    assert queued4["stages_to_run"] == ["stage2", "stage3"]
    rev4, job4 = await _finish(service, queued4)
    assert rev4["parent_revision_id"] == "rev_1"
    assert rev4["stage1_art_path"] == rev1["stage1_art_path"]

    tree = service.list_revisions(project_id)
    assert tree["latest_revision_id"] == "rev_4"
    parents = {row["revision_id"]: row["parent_revision_id"] for row in tree["revisions"]}
    assert parents == {"rev_1": None, "rev_2": "rev_1", "rev_3": "rev_2", "rev_4": "rev_1"}

    detail = service.get_revision_detail(project_id, "rev_3")
    assert detail["config"]["output_format"] == "dst"
    assert detail["linter_report"]["metrics"]["stitch_count"] > 0
    assert detail["stages_reused"] == ["stage1", "stage2"]


@pytest.mark.asyncio
async def test_style_change_runs_stage1_again(service: EmbroideryService, photo_path: Path):
    started = await service.start_project(image_source=str(photo_path), config=base_config())
    rev1, _ = await _finish(service, started)
    queued = await service.revise_project(
        project_id=started["project_id"],
        base_revision_id="rev_1",
        overrides={"style_preset": "kawaii_chibi", "edit_mode": "from_raw"},
    )
    assert queued["stages_to_run"] == ["stage1", "stage2", "stage3"]
    assert queued["stages_reused"] == []
    rev2, _ = await _finish(service, queued)
    assert rev2["stages_executed"] == ["stage1", "stage2", "stage3"]
    assert rev2["stage1_art_path"] != rev1["stage1_art_path"]
    assert rev2["reused_from_revision_id"] is None


@pytest.mark.asyncio
async def test_direct_posterize_skips_ai_stage_entirely(service: EmbroideryService, photo_path: Path):
    config = base_config(generation_mode="direct_posterize", bg_removal="auto_white", max_colors=5)
    started = await service.start_project(image_source=str(photo_path), config=config)
    assert started["stages_planned"] == ["stage2", "stage3"]
    rev1, _ = await _finish(service, started)
    assert rev1["stage1_art_path"] is None
    assert rev1["stages_executed"] == ["stage2", "stage3"]
    assert (service.settings.resolved_data_dir / rev1["stage2_clean_path"]).exists()

    # Only a stitch setting changes: direct posterize keeps both earlier stages.
    queued = await service.revise_project(
        project_id=started["project_id"],
        base_revision_id="rev_1",
        overrides={"output_format": "jef", "density_mm": 0.6},
    )
    assert queued["stages_to_run"] == ["stage3"]
    rev2, _ = await _finish(service, queued)
    assert rev2["stages_executed"] == ["stage3"]
    assert rev2["stage2_clean_path"] == rev1["stage2_clean_path"]
    assert "jef" in rev2["stitch_paths"]


@pytest.mark.asyncio
async def test_switching_ai_to_direct_posterize_drops_stage1(service: EmbroideryService, photo_path: Path):
    started = await service.start_project(image_source=str(photo_path), config=base_config())
    await _finish(service, started)
    queued = await service.revise_project(
        project_id=started["project_id"],
        base_revision_id="rev_1",
        overrides={"generation_mode": "direct_posterize"},
    )
    assert queued["stages_to_run"] == ["stage2", "stage3"]
    assert queued["stages_reused"] == []
    rev, _ = await _finish(service, queued)
    assert rev["stage1_art_path"] is None
    assert rev["reused_stages"] == []
    assert rev["reused_from_revision_id"] is None
    detail = service.get_revision_detail(started["project_id"], rev["id"])
    assert detail["stages_reused"] == []
    assert detail["stage1_art_url"] == ""


@pytest.mark.asyncio
async def test_force_stage_from_overrides_planner(service: EmbroideryService, photo_path: Path):
    started = await service.start_project(image_source=str(photo_path), config=base_config())
    await _finish(service, started)
    project_id = started["project_id"]
    queued = await service.revise_project(
        project_id=project_id,
        base_revision_id="rev_1",
        overrides={"max_colors": 3},
        force_stage_from="stage1",
    )
    assert queued["stages_to_run"] == ["stage1", "stage2", "stage3"]
    rev, _ = await _finish(service, queued)
    assert rev["stages_executed"] == ["stage1", "stage2", "stage3"]
    assert rev["reused_from_revision_id"] is None
