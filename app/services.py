"""Application service layer shared by the REST API and the MCP tools.

Everything that touches storage, image ingestion, job dispatch, revision trees,
signed upload links and export bundles lives here so both interfaces stay thin
and behave identically.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import io
import json
import logging
import time
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import quote

import httpx
from PIL import Image, ImageOps
from pydantic import ValidationError

from app import pes_v9
from app.config import Settings
from app.db import Database, utcnow
from app.models import (
    ProjectConfig,
    StagePlan,
    diff_configs,
)
from app.pipeline.orchestrator import PipelineOutput, diff_and_plan_stages, run_pipeline
from app.pipeline.palettes import BRAND_LABELS, THREAD_TABLES
from app.pipeline.stage3_digitize import (
    OUTLINE_MODES,
    STITCH_STYLES,
    SUPPORTED_FORMATS,
    reformat_stitch_file,
)
from app.prompts.presets import GENERATION_MODES, PAINTERLY_DEFAULT_PROMPT, describe_presets
from app.providers import provider_status, require_image_provider
from app.workers.job_runner import JobRunner

log = logging.getLogger(__name__)

STAGE_ORDER = ("stage1", "stage2", "stage3")


class ServiceError(RuntimeError):
    """User-facing error with a machine-readable code."""

    def __init__(self, message: str, *, code: str = "invalid_request", status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class NotFoundError(ServiceError):
    def __init__(self, message: str):
        super().__init__(message, code="not_found", status_code=404)


class EmbroideryService:
    def __init__(self, settings: Settings):
        self.settings = settings
        require_image_provider(settings)
        settings.ensure_directories()
        self.db = Database(settings.db_path)
        self.db.init_schema()
        self.runner = JobRunner(self)
        self._started = False

    # ------------------------------------------------------------------ setup
    async def start(self) -> None:
        if self._started:
            return
        self.settings.ensure_directories()
        await self.runner.start()
        self._started = True
        await self._recover_jobs()
        log.info("service started (data_dir=%s)", self.settings.resolved_data_dir)

    async def stop(self) -> None:
        if not self._started:
            return
        await self.runner.stop()
        self._started = False
        log.info("service stopped")

    async def _recover_jobs(self) -> None:
        """Requeue jobs left queued/running by a previous process.

        The queue itself is in-memory, but the job rows and revision artifacts are on
        disk. Without this, a restart in the middle of a digitization would leave a
        revision stuck forever. Re-running is safe: stage files are overwritten
        deterministically.
        """

        stale = self.db.list_jobs_by_status(("queued", "running"))
        for job in stale:
            if job["status"] == "running":
                self.db.update_job(
                    job["id"],
                    status="queued",
                    stage="recovered",
                    progress=0,
                    message="服务重启后重新排队",
                    error=None,
                )
                revision = self.db.get_revision(job["project_id"], job["revision_id"])
                if revision and revision["status"] not in ("completed", "failed"):
                    self.db.update_revision(job["project_id"], revision["id"], status="queued")
            await self.runner.enqueue(job["id"])
        if stale:
            log.info("recovered %s unfinished job(s) from the database", len(stale))

    # ------------------------------------------------------------------ paths
    def abs_path(self, relative: str | Path) -> Path:
        root = self.settings.resolved_data_dir.resolve()
        candidate = (root / str(relative)).resolve()
        try:
            candidate.relative_to(root)
        except ValueError as exc:
            raise ServiceError("path escapes the data directory", code="path_traversal", status_code=400) from exc
        return candidate

    def rel_path(self, path: Path) -> str:
        root = self.settings.resolved_data_dir.resolve()
        try:
            return path.resolve().relative_to(root).as_posix()
        except ValueError as exc:
            raise ServiceError("path is outside the data directory") from exc

    def revision_dir(self, project_id: str, revision_id: str) -> Path:
        path = self.settings.projects_dir / project_id / revision_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def file_url(self, relative: str) -> str:
        if not relative:
            return ""
        return f"{self.settings.base_url}/files/{quote(relative, safe='/')}"

    @staticmethod
    def dumps(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    # ---------------------------------------------------------------- options
    def describe_options(self) -> dict[str, Any]:
        return {
            "style_presets": describe_presets(),
            "default_prompts": {"painterly_thread_blocks": PAINTERLY_DEFAULT_PROMPT},
            "generation_modes": list(GENERATION_MODES.values()),
            "providers": provider_status(self.settings),
            "stitch_styles": [
                {"id": "fill", "name": "榻榻米填充", "description": "蛇形走针，色块的主力填充方式。"},
                {"id": "ripple", "name": "波纹填充", "description": "沿形状向内收缩的同心轮廓填充。"},
                {"id": "contour", "name": "轮廓绣", "description": "只走轮廓线，适合线稿风格。"},
                {"id": "meander", "name": "漫游填充", "description": "松弛蜿蜒的填充，带手绣质感。"},
                {"id": "cross_stitch", "name": "十字绣", "description": "十字绣风格填充，适合复古布贴。"},
                {"id": "centre_line", "name": "中心线", "description": "单条中心线，最快最简。"},
            ],
            "outline_modes": [
                {"id": "none", "name": "无轮廓"},
                {"id": "single_run", "name": "单线跑针", "description": "一圈连续跑针轮廓。"},
                {"id": "triple_run", "name": "三线跑针", "description": "三圈走针，轮廓更粗。"},
                {"id": "satin_border", "name": "缎面边框", "description": "适合布贴的厚缎面边框。"},
            ],
            "thread_brands": [
                {"id": brand, "name": BRAND_LABELS.get(brand, brand), "colors": len(THREAD_TABLES.get(brand, ()))}
                for brand in ("brother", "dmc", "madeira", "none")
            ],
            "fabric_presets": ["cotton", "knit", "cap", "fleece", "felt"],
            "fabric_options": [
                {"id": "cotton", "name": "棉布"},
                {"id": "knit", "name": "针织"},
                {"id": "cap", "name": "帽片"},
                {"id": "fleece", "name": "抓绒"},
                {"id": "felt", "name": "毛毡"},
            ],
            "bg_removal_modes": [
                {"id": "auto_white", "name": "自动抠白", "description": "去除与画面边缘连通的近白背景。"},
                {"id": "rembg", "name": "AI 抠图 / GrabCut", "description": "安装 rembg 时用 AI 抠图，否则自动回退到 GrabCut。"},
                {"id": "none", "name": "保留背景"},
            ],
            "formats": list(SUPPORTED_FORMATS),
            "limits": {
                "max_colors": {"min": 2, "max": 12},
                "min_region_px": {"min": 2, "max": 5000},
                "width_mm": {"min": 20.0, "max": 300.0},
                "density_mm": {"min": 0.2, "max": 1.5},
                "pull_comp_mm": {"min": 0.0, "max": 1.5},
                "hoop_size_mm": "100x100",
            },
            "defaults": ProjectConfig().model_dump(),
            "conversation_guide": (
                "要更换画风，调用 revise_embroidery_project 并传入新的 style_preset 和 "
                "edit_mode='from_raw'。做局部微调（项圈颜色、耳朵形状）时传 prompt_delta 并设 "
                "edit_mode='refine_previous'，这样会编辑上一版画面而不是重新生成。只改 "
                "max_colors/thread_brand/min_region_px 会复用阶段 1；只改针法设置会同时复用阶段 1 和 2。"
                "传入 base_revision_id 可以从任意历史修订分支。"
            ),
        }

    # --------------------------------------------------------------- ingestion
    async def ingest_image_source(self, source: str, *, kind: str = "upload") -> dict[str, Any]:
        source = (source or "").strip()
        if not source:
            raise ServiceError("image_source is required", code="missing_image_source")
        existing = self.db.get_asset(source)
        if existing:
            return existing

        if source.startswith("data:image/"):
            try:
                header, payload = source.split(",", 1)
                data = base64.b64decode(payload)
            except Exception as exc:  # noqa: BLE001
                raise ServiceError(f"invalid data URI: {exc}", code="bad_data_uri") from exc
            return await self.store_image_bytes(data, filename="data-uri.png", mime="image/png", kind=kind)

        if source.startswith(("http://", "https://")):
            if kind == "style_ref" and not source.startswith(("http://", "https://")):
                raise ServiceError("style_ref_source must be an asset_id or URL")
            try:
                timeout = httpx.Timeout(connect=10.0, read=60.0, write=30.0, pool=10.0)
                async with httpx.AsyncClient(follow_redirects=True, timeout=timeout) as client:
                    response = await client.get(source)
                    response.raise_for_status()
                    limit = int(self.settings.max_upload_mb * 1024 * 1024)
                    length = response.headers.get("content-length")
                    if length and int(length) > limit:
                        raise ServiceError(
                            f"remote image is larger than MAX_UPLOAD_MB={self.settings.max_upload_mb}",
                            code="image_too_large",
                            status_code=413,
                        )
                    data = response.content
                    if len(data) > limit:
                        raise ServiceError("remote image is too large", code="image_too_large", status_code=413)
                    filename = source.rsplit("/", 1)[-1].split("?")[0] or "remote.png"
                    mime = response.headers.get("content-type", "image/png").split(";")[0]
            except ServiceError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise ServiceError(f"could not download image_source: {exc}", code="download_failed") from exc
            return await self.store_image_bytes(data, filename=filename, mime=mime, kind=kind)

        if source.startswith("file://"):
            source = source[len("file://") :]

        # Chat clients on Windows often pass C:\Users\... paths. Translate them to
        # the WSL mount (/mnt/c/...) so STDIO MCP sessions can read the same file.
        if len(source) > 2 and source[1] == ":" and source[2] in ("\\", "/"):
            source = "/mnt/" + source[0].lower() + "/" + source[2:].replace("\\", "/")

        path = Path(source).expanduser()
        if path.exists() and path.is_file():
            if not self.settings.allow_local_paths:
                raise ServiceError(
                    "local filesystem paths are disabled; upload the file or set ALLOW_LOCAL_PATHS=true",
                    code="local_paths_disabled",
                )
            data = path.read_bytes()
            return await self.store_image_bytes(data, filename=path.name, mime="image/png", kind=kind)

        raise ServiceError(
            "image_source must be an asset_id returned by /api/v1/uploads, an http(s) URL, "
            "or an existing local file path when ALLOW_LOCAL_PATHS=true",
            code="unresolvable_source",
        )

    async def store_image_bytes(self, data: bytes, *, filename: str, mime: str = "image/png", kind: str = "upload") -> dict[str, Any]:
        limit = int(self.settings.max_upload_mb * 1024 * 1024)
        if not data:
            raise ServiceError("uploaded file is empty", code="empty_file")
        if len(data) > limit:
            raise ServiceError(
                f"uploaded file exceeds MAX_UPLOAD_MB={self.settings.max_upload_mb}",
                code="image_too_large",
                status_code=413,
            )
        try:
            with Image.open(io.BytesIO(data)) as image:
                image = ImageOps.exif_transpose(image)
                image.thumbnail((4096, 4096))
                if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
                    rgba = image.convert("RGBA")
                    canvas = Image.new("RGB", rgba.size, "#FFFFFF")
                    canvas.paste(rgba, mask=rgba.split()[-1])
                    image = canvas
                else:
                    image = image.convert("RGB")
                png = io.BytesIO()
                image.save(png, format="PNG", optimize=True)
                width, height = image.size
        except Exception as exc:  # noqa: BLE001 - uploads are untrusted
            raise ServiceError(f"file is not a readable image: {exc}", code="invalid_image") from exc

        asset_name = f"{uuid.uuid4().hex}.png"
        target = self.settings.assets_dir / asset_name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(png.getvalue())
        digest = hashlib.sha256(data).hexdigest()
        asset = self.db.add_asset(
            filename=filename or asset_name,
            mime="image/png",
            rel_path=f"assets/{asset_name}",
            sha256=digest,
            width=width,
            height=height,
            kind=kind,
            meta={"source_mime": mime, "bytes": len(data)},
        )
        log.info("stored asset %s (%sx%s, %s bytes)", asset["id"], width, height, len(png.getvalue()))
        return asset

    # --------------------------------------------------------------- projects
    async def start_project(
        self,
        *,
        image_source: str,
        config: ProjectConfig,
        name: str = "",
        note: str = "",
        style_ref_source: str = "",
    ) -> dict[str, Any]:
        asset = await self.ingest_image_source(image_source, kind="upload")
        if style_ref_source:
            style_asset = await self.ingest_image_source(style_ref_source, kind="style_ref")
            config = config.model_copy(update={"style_ref_asset_id": style_asset["id"]})

        project = self.db.create_project(
            name=name.strip() or self._suggest_name(asset),
            base_asset_id=asset["id"],
            meta={"note": note, "original_filename": asset["filename"]},
        )
        plan = diff_and_plan_stages(None, config)
        revision = self.db.create_revision(
            project_id=project["id"],
            config=config.model_dump(),
            parent_revision_id=None,
            stages_planned=plan.stages,
        )
        self.db.update_project_latest(project["id"], revision["id"])
        job = self.db.create_job(
            project_id=project["id"],
            revision_id=revision["id"],
            kind="create",
            payload={"stages_planned": plan.stages, "reasons": plan.reasons},
        )
        await self.runner.enqueue(job["id"])
        log.info("project %s started (%s) job %s", project["id"], revision["id"], job["id"])
        return {
            "project_id": project["id"],
            "revision_id": revision["id"],
            "job_id": job["id"],
            "status": job["status"],
            "stages_planned": plan.stages,
            "reasons": plan.reasons,
            "original_url": self.file_url(asset["rel_path"]),
            "message": (
                "项目已创建。轮询 get_job_status(job_id) 直到 status='completed'，"
                "返回结果会包含阶段预览、绣花文件和质检报告。"
            ),
        }

    async def revise_project(
        self,
        *,
        project_id: str,
        base_revision_id: str = "latest",
        overrides: dict[str, Any] | None = None,
        force_stage_from: str = "auto",
    ) -> dict[str, Any]:
        project = self._project_or_raise(project_id)
        base_id = self.db.resolve_revision_id(project_id, base_revision_id)
        if not base_id:
            raise NotFoundError(f"revision {base_revision_id!r} not found in project {project_id}")
        base_revision = self.db.get_revision(project_id, base_id)
        if not base_revision:
            raise NotFoundError(f"revision {base_id} not found")
        base_config = ProjectConfig(**base_revision["config"])
        try:
            config = base_config.merged(overrides or {})
            plan = diff_and_plan_stages(base_config, config, force_stage_from)
        except ValidationError as exc:
            raise ServiceError(
                "invalid revision overrides: " + "; ".join(
                    f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
                    for error in exc.errors()
                ),
                code="invalid_config",
                status_code=422,
            ) from exc
        except ValueError as exc:
            raise ServiceError(str(exc), code="invalid_config", status_code=422) from exc
        revision = self.db.create_revision(
            project_id=project_id,
            config=config.model_dump(),
            parent_revision_id=base_id,
            stages_planned=plan.stages,
        )
        self.db.update_project_latest(project_id, revision["id"])
        job = self.db.create_job(
            project_id=project_id,
            revision_id=revision["id"],
            kind="revise",
            payload={
                "base_revision_id": base_id,
                "force_stage_from": force_stage_from,
                "stages_planned": plan.stages,
                "changed_fields": plan.changed_fields,
            },
        )
        await self.runner.enqueue(job["id"])
        reused: list[str] = []
        if (
            config.generation_mode != "direct_posterize"
            and "stage1" not in plan.stages
            and base_revision.get("stage1_art_path")
        ):
            reused.append("stage1")
        if "stage2" not in plan.stages:
            reused.append("stage2")
        if "stage3" not in plan.stages:
            reused.append("stage3")
        log.info(
            "project %s revision %s planned %s (reuse %s)",
            project_id,
            revision["id"],
            plan.stages,
            reused,
        )
        return {
            "project_id": project_id,
            "revision_id": revision["id"],
            "parent_revision_id": base_id,
            "job_id": job["id"],
            "status": job["status"],
            "stages_to_run": plan.stages,
            "stages_reused": reused,
            "changed_fields": plan.changed_fields,
            "reasons": plan.reasons,
            "message": (
                f"修订已排队。阶段 1 将{'执行' if 'stage1' in plan.stages else '复用'}；"
                f"stages_to_run={plan.stages}。"
            ),
        }

    # ------------------------------------------------------------------- jobs
    async def run_job_now(self, job_id: str) -> dict[str, Any] | None:
        job = self.db.get_job(job_id)
        if not job:
            log.warning("job %s not found", job_id)
            return None
        if job["status"] != "queued":
            log.info("job %s already %s; skipping", job_id, job["status"])
            return job
        revision = self.db.get_revision(job["project_id"], job["revision_id"])
        project = self.db.get_project(job["project_id"])
        if not revision or not project:
            self.fail_job_unexpected(job_id, "job references a missing project or revision")
            return self.db.get_job(job_id)

        self.db.update_job(job_id, status="running", stage="starting", progress=2, message="开始处理")
        self.db.update_revision(project["id"], revision["id"], status="running")
        parent = None
        if revision.get("parent_revision_id"):
            parent = self.db.get_revision(project["id"], revision["parent_revision_id"])

        executed: list[str] = []
        try:
            plan = StagePlan(
                stages=list(revision.get("stages_planned") or []),
                reasons=[],
                changed_fields=diff_configs(
                    ProjectConfig(**parent["config"]) if parent else None,
                    ProjectConfig(**revision["config"]),
                ),
                force_stage_from=(job.get("payload") or {}).get("force_stage_from", "auto"),
            )
            if not plan.stages:
                # Defensive fallback for manually inserted revisions.
                plan = diff_and_plan_stages(
                    ProjectConfig(**parent["config"]) if parent else None,
                    ProjectConfig(**revision["config"]),
                )

            def progress(percent: int, stage: str, message: str) -> None:
                self.db.update_job(
                    job_id,
                    status="running",
                    stage=stage,
                    progress=max(0, min(99, int(percent))),
                    message=message,
                )

            output: PipelineOutput = await run_pipeline(
                service=self,
                project=project,
                revision=revision,
                parent=parent,
                plan=plan,
                progress=progress,
            )
            executed = output.stages_executed
            digitized = output.digitize
            v9_upgraded = False
            v9_stroke_mode = pes_v9.resolve_stroke_mode(ProjectConfig(**revision["config"]))
            if pes_v9.enabled(self.settings):
                # Hand out a design PE-DESIGN can edit as shapes, not just as stitches,
                # while keeping the real PEC and any embedded ZZSVG001 editable SVG.
                v9_res = pes_v9.upgrade_many(
                    (self.abs_path(self.rel_path(path)) for path in digitized.stitch_paths.values()),
                    svg_path=digitized.editable_svg_path,
                    hoop_size_mm=digitized.linter.hoop_size_mm,
                    settings=self.settings,
                    stroke_mode=v9_stroke_mode,
                )
                v9_upgraded = any(v9_res.values())
            stitch_paths = {fmt: self.rel_path(path) for fmt, path in digitized.stitch_paths.items()}
            primary_rel = self.rel_path(digitized.primary_path)
            stats = {**digitized.stats}
            stats.pop("thread_palette", None)
            if v9_upgraded and "pes" in digitized.stitch_paths:
                pes_file = digitized.stitch_paths["pes"]
                stats["pes_version"] = "#PES0090"
                stats["v9_objects"] = True
                stats["v9_stroke_mode"] = v9_stroke_mode
                stats["stitch_only_pes"] = pes_file.with_name(pes_file.stem + ".stitch-only.pes").name
                digitized.linter.metrics.pes_version = "#PES0090"
            else:
                stats["v9_objects"] = False
            if digitized.editable_svg_path and digitized.editable_svg_path.exists():
                stats["editable_svg_rel"] = self.rel_path(digitized.editable_svg_path)
            if digitized.regions_json_path and digitized.regions_json_path.exists():
                stats["regions_json_rel"] = self.rel_path(digitized.regions_json_path)

            self.db.complete_revision(
                project["id"],
                revision["id"],
                stages_executed_json=self.dumps(executed),
                reused_stages_json=self.dumps(output.reused_stages),
                reused_from_revision_id=output.reused_from_revision_id,
                stage1_art_path=output.stage1_art_path,
                stage2_clean_path=output.stage2_clean_path,
                stitch_path=primary_rel,
                stitch_paths_json=self.dumps(stitch_paths),
                preview_path=self.rel_path(digitized.preview_path),
                worksheet_path=self.rel_path(digitized.worksheet_path),
                worksheet_json_path=self.rel_path(digitized.worksheet_json_path),
                thread_palette_json=self.dumps(output.palette),
                linter_json=self.dumps(digitized.linter.model_dump()),
                stitch_stats_json=self.dumps(stats),
                error=None,
            )
            self.db.update_project_latest(project["id"], revision["id"])
            refreshed = self.db.get_revision(project["id"], revision["id"])
            payload = self.revision_payload(project, refreshed) if refreshed else {}
            self.db.update_job(
                job_id,
                status="completed",
                stage="done",
                progress=100,
                message="任务完成",
                error=None,
                result_json=self.dumps(payload),
            )
            log.info(
                "job %s completed: %s stitches, stages=%s",
                job_id,
                digitized.linter.metrics.stitch_count,
                executed,
            )
            return self.db.get_job(job_id)
        except Exception as exc:  # noqa: BLE001 - report everything to the caller
            message = f"{type(exc).__name__}: {exc}"
            log.exception("job %s failed", job_id)
            self.db.fail_revision(project["id"], revision["id"], message)
            self.db.update_job(
                job_id,
                status="failed",
                stage="failed",
                progress=100,
                message="处理失败",
                error=message,
                result_json=self.dumps(
                    {
                        "project_id": project["id"],
                        "revision_id": revision["id"],
                        "stages_executed": executed,
                    }
                ),
            )
            return self.db.get_job(job_id)

    def fail_job_unexpected(self, job_id: str, traceback_text: str) -> None:
        job = self.db.get_job(job_id)
        if not job:
            return
        self.db.update_job(
            job_id,
            status="failed",
            stage="failed",
            progress=100,
            message="后台任务异常退出",
            error=traceback_text[-4000:],
        )
        revision = self.db.get_revision(job["project_id"], job["revision_id"])
        if revision and revision["status"] not in ("completed", "failed"):
            self.db.fail_revision(job["project_id"], revision["id"], traceback_text[-2000:])

    def get_job_status(self, job_id: str) -> dict[str, Any]:
        job = self.db.get_job(job_id)
        if not job:
            raise NotFoundError(f"job {job_id} not found")
        revision = self.db.get_revision(job["project_id"], job["revision_id"])
        project = self.db.get_project(job["project_id"])
        payload: dict[str, Any] = {}
        if revision and project:
            payload = self.revision_payload(project, revision)
        status = {
            "job_id": job["id"],
            "project_id": job["project_id"],
            "revision_id": job["revision_id"],
            "kind": job["kind"],
            "status": job["status"],
            "stage": job["stage"],
            "progress": job["progress"],
            "message": job["message"],
            "error": job["error"],
            "created_at": job["created_at"],
            "updated_at": job["updated_at"],
        }
        merged = {**payload, **status}
        if job["result"]:
            # Stored result is a snapshot; live revision payload above wins, but keep
            # any extra keys the job recorded (e.g. error hints).
            merged = {**job["result"], **merged}
        return merged

    # -------------------------------------------------------------- revisions
    def list_revisions(self, project_id: str) -> dict[str, Any]:
        project = self._project_or_raise(project_id)
        revisions = self.db.list_revisions(project_id)
        by_id = {revision["id"]: revision for revision in revisions}
        summaries = []
        for revision in revisions:
            parent = by_id.get(revision.get("parent_revision_id") or "")
            parent_config = ProjectConfig(**parent["config"]) if parent else None
            config = ProjectConfig(**revision["config"])
            changed = diff_configs(parent_config, config)
            linter = revision.get("linter") or {}
            metrics = (linter or {}).get("metrics") or {}
            warnings = (linter or {}).get("warnings") or []
            payload = self.revision_payload(project, revision)
            summaries.append(
                {
                    "revision_id": revision["id"],
                    "parent_revision_id": revision.get("parent_revision_id"),
                    "seq": revision["seq"],
                    "status": revision["status"],
                    "created_at": revision["created_at"],
                    "completed_at": revision.get("completed_at"),
                    "stages_executed": revision.get("stages_executed") or [],
                    "stages_planned": revision.get("stages_planned") or [],
                    "reused_from_revision_id": revision.get("reused_from_revision_id"),
                    "changed_summary": changed,
                    "stitch_count": metrics.get("stitch_count", 0),
                    "color_changes": metrics.get("color_changes", 0),
                    "linter_warning_count": len([w for w in warnings if w.get("severity") in ("warning", "error")]),
                    "preview_url": payload.get("stitch_preview_url", ""),
                    "stage1_art_url": payload.get("stage1_art_url", ""),
                    "stage2_clean_url": payload.get("stage2_clean_url", ""),
                    "stitch_preview_url": payload.get("stitch_preview_url", ""),
                    "embroidery_file_url": payload.get("embroidery_file_url", ""),
                    "worksheet_url": payload.get("worksheet_url", ""),
                    "format": config.output_format,
                    "error": revision.get("error"),
                }
            )
        return {
            "project_id": project_id,
            "latest_revision_id": project.get("latest_revision_id"),
            "revisions": summaries,
        }

    def get_revision_detail(self, project_id: str, revision_id: str = "latest") -> dict[str, Any]:
        project = self._project_or_raise(project_id)
        resolved = self.db.resolve_revision_id(project_id, revision_id)
        if not resolved:
            raise NotFoundError(f"revision {revision_id!r} not found in project {project_id}")
        revision = self.db.get_revision(project_id, resolved)
        if not revision:
            raise NotFoundError(f"revision {resolved} not found")
        return self.revision_payload(project, revision)

    def revision_payload(self, project: dict[str, Any], revision: dict[str, Any]) -> dict[str, Any]:
        config = ProjectConfig(**revision["config"])
        stitch_paths: dict[str, str] = revision.get("stitch_paths") or {}
        linter = revision.get("linter") or None
        stats = revision.get("stitch_stats") or None
        palette = revision.get("thread_palette") or []
        executed = revision.get("stages_executed") or []
        reused = revision.get("reused_stages")
        if reused is None:
            reused = []
        base_asset = self.db.get_asset(project["base_asset_id"]) if project.get("base_asset_id") else None
        editable_svg_rel = (stats or {}).get("editable_svg_rel") or ""
        regions_json_rel = (stats or {}).get("regions_json_rel") or ""
        urls = {
            "stage1_art_url": self.file_url(revision.get("stage1_art_path") or ""),
            "stage2_clean_url": self.file_url(revision.get("stage2_clean_path") or ""),
            "stitch_preview_url": self.file_url(revision.get("preview_path") or ""),
            "embroidery_file_url": self.file_url(stitch_paths.get(config.output_format) or revision.get("stitch_path") or ""),
            "editable_svg_url": self.file_url(editable_svg_rel),
            "regions_json_url": self.file_url(regions_json_rel),
            "worksheet_url": self.file_url(revision.get("worksheet_path") or ""),
            "worksheet_json_url": self.file_url(revision.get("worksheet_json_path") or ""),
            "original_photo_url": self.file_url(base_asset["rel_path"]) if base_asset else "",
            "download_urls": {
                fmt: self.file_url(relative) for fmt, relative in sorted(stitch_paths.items())
            },
        }
        return {
            "project_id": project["id"],
            "revision_id": revision["id"],
            "parent_revision_id": revision.get("parent_revision_id"),
            "status": revision["status"],
            "config": config.model_dump(),
            "format": config.output_format,
            "stages_planned": revision.get("stages_planned") or [],
            "stages_executed": executed,
            "stages_reused": reused,
            "reused_from_revision_id": revision.get("reused_from_revision_id"),
            "thread_palette": palette,
            "linter_report": linter,
            "stitch_stats": stats,
            "region_count": int((stats or {}).get("region_count") or 0),
            "engine": (stats or {}).get("engine") or ((linter or {}).get("metrics") or {}).get("engine", ""),
            "files": sorted(stitch_paths),
            "download_urls": urls["download_urls"],
            "created_at": revision["created_at"],
            "completed_at": revision.get("completed_at"),
            "error": revision.get("error"),
            **urls,
        }

    # ------------------------------------------------------------------ export
    def export_bundle(
        self,
        *,
        project_id: str,
        revision_id: str = "latest",
        formats: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        project = self._project_or_raise(project_id)
        resolved = self.db.resolve_revision_id(project_id, revision_id)
        if not resolved:
            raise NotFoundError(f"revision {revision_id!r} not found")
        revision = self.db.get_revision(project_id, resolved)
        if not revision:
            raise NotFoundError(f"revision {resolved} not found")
        if revision["status"] != "completed":
            raise ServiceError(
                f"revision {resolved} is {revision['status']}; export after the job completes",
                code="revision_not_ready",
                status_code=409,
            )
        config = ProjectConfig(**revision["config"])
        requested = [str(fmt).lower() for fmt in (formats or [config.output_format])]
        requested = [fmt for fmt in requested if fmt in SUPPORTED_FORMATS]
        if not requested:
            raise ServiceError(f"no supported formats requested; choose from {list(SUPPORTED_FORMATS)}")
        requested = list(dict.fromkeys(requested))

        stitch_paths: dict[str, str] = dict(revision.get("stitch_paths") or {})
        if not stitch_paths and revision.get("stitch_path"):
            stitch_paths[config.output_format] = revision["stitch_path"]
        if not stitch_paths:
            raise ServiceError("revision has no stitch files to export", code="no_stitch_files", status_code=409)

        v9_stroke_mode = pes_v9.resolve_stroke_mode(config)
        primary_rel = stitch_paths.get(config.output_format) or next(iter(stitch_paths.values()))
        primary_path = self.abs_path(primary_rel)
        for fmt in requested:
            if fmt in stitch_paths and self.abs_path(stitch_paths[fmt]).exists():
                continue
            target = self.revision_dir(project_id, resolved) / f"design.{fmt}"
            try:
                reformat_stitch_file(primary_path, target)
                if fmt == "pes" and pes_v9.enabled(self.settings):
                    pes_v9.convert(target, settings=self.settings, stroke_mode=v9_stroke_mode)
                stitch_paths[fmt] = self.rel_path(target)
                log.info("export: converted %s -> %s", primary_path.name, fmt)
            except Exception as exc:  # noqa: BLE001
                raise ServiceError(
                    f"could not produce {fmt} from the existing stitch file: {exc}",
                    code="format_conversion_failed",
                    status_code=500,
                ) from exc
        if stitch_paths != (revision.get("stitch_paths") or {}):
            self.db.update_revision(project_id, resolved, stitch_paths_json=self.dumps(stitch_paths))

        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        bundle_name = f"pet-embroidery-{project_id}-{resolved}-{stamp}.zip"
        bundle_path = self.settings.exports_dir / bundle_name
        self.settings.exports_dir.mkdir(parents=True, exist_ok=True)
        folder = f"pet-embroidery-{project_id}-{resolved}"
        included: list[str] = []

        metadata = {
            "project_id": project_id,
            "revision_id": resolved,
            "config": config.model_dump(),
            "linter": revision.get("linter"),
            "thread_palette": revision.get("thread_palette") or [],
            "engine": (revision.get("stitch_stats") or {}).get("engine", ""),
            "formats": requested,
            "exported_at": utcnow(),
        }

        with zipfile.ZipFile(bundle_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for fmt in requested:
                relative = stitch_paths.get(fmt)
                if not relative:
                    continue
                path = self.abs_path(relative)
                if path.exists() and fmt == "pes" and pes_v9.enabled(self.settings):
                    # Revisions digitized before the object layer existed get upgraded
                    # on export, so every download is shapes, not just stitches.
                    pes_v9.convert(path, settings=self.settings, stroke_mode=v9_stroke_mode)
                if path.exists():
                    archive.write(path, f"{folder}/design.{fmt}")
                    included.append(path.name)
                    # Keep the stitch-level original next to the object container so a
                    # shop that only needs stitches can tell the two apart.
                    plain = path.with_name(path.stem + ".stitch-only" + path.suffix)
                    if plain.exists():
                        archive.write(plain, f"{folder}/design.stitch-only.{fmt}")
                        included.append(plain.name)
            rev_stats = revision.get("stitch_stats") or {}
            rev_dir = self.revision_dir(project_id, resolved)
            svg_rel = rev_stats.get("editable_svg_rel") or (
                self.rel_path(rev_dir / "design_editable.svg") if (rev_dir / "design_editable.svg").exists() else ""
            )
            regions_rel = rev_stats.get("regions_json_rel") or (
                self.rel_path(rev_dir / "regions.json") if (rev_dir / "regions.json").exists() else ""
            )
            extras = [
                ("stage3_preview.png", revision.get("preview_path"), "stitch_preview.png"),
                ("stage2_clean.png", revision.get("stage2_clean_path"), "stage2_clean.png"),
                ("design_editable.svg", svg_rel, "design_editable.svg"),
                ("regions.json", regions_rel, "regions.json"),
                ("worksheet.html", revision.get("worksheet_path"), "worksheet.html"),
                ("worksheet.json", revision.get("worksheet_json_path"), "worksheet.json"),
            ]
            for label, relative, arcname in extras:
                if not relative:
                    continue
                path = self.abs_path(relative)
                if path.exists():
                    archive.write(path, f"{folder}/{arcname}")
                    included.append(label)
            archive.writestr(f"{folder}/metadata.json", json.dumps(metadata, indent=2, ensure_ascii=False))

        return {
            "project_id": project_id,
            "revision_id": resolved,
            "bundle_url": self.file_url(f"exports/{bundle_name}"),
            "bundle_name": bundle_name,
            "files": included + ["metadata.json"],
            "formats": requested,
        }

    # ------------------------------------------------------------------ uploads
    def create_upload_session(self, note: str = "", base_url: str | None = None) -> dict[str, Any]:
        session_id = uuid.uuid4().hex
        expires = int(time.time()) + int(self.settings.upload_token_ttl_s or 3600)
        signature = hmac.new(
            self.settings.upload_secret.encode("utf-8"),
            f"{session_id}.{expires}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        raw = f"{session_id}.{expires}.{signature}".encode("utf-8")
        token = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
        base = (base_url or self.settings.base_url).rstrip("/")
        studio_url = f"{base}/studio?upload_token={quote(token)}"
        expires_at = datetime.fromtimestamp(expires, tz=timezone.utc).isoformat(timespec="seconds")
        return {
            "session_id": session_id,
            "upload_token": token,
            "upload_url": studio_url,
            "studio_url": studio_url,
            "expires_at": expires_at,
            "note": note,
            "widget_uri": "ui://widget/embroidery-studio.html",
            "widget_url": f"{base}/studio",
            "upload_endpoint": f"{base}/api/v1/uploads",
        }

    def verify_upload_token(self, token: str) -> str:
        token = (token or "").strip()
        if not token:
            raise ServiceError("missing upload token", code="missing_upload_token", status_code=401)
        try:
            padded = token + "=" * (-len(token) % 4)
            decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
            session_id, expires_raw, signature = decoded.split(".", 2)
            expires = int(expires_raw)
        except Exception as exc:  # noqa: BLE001
            raise ServiceError("invalid upload token", code="invalid_upload_token", status_code=401) from exc
        if expires < int(time.time()):
            raise ServiceError("upload token expired", code="expired_upload_token", status_code=401)
        expected = hmac.new(
            self.settings.upload_secret.encode("utf-8"),
            f"{session_id}.{expires}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(expected, signature):
            raise ServiceError("invalid upload token signature", code="invalid_upload_token", status_code=401)
        return session_id

    # ------------------------------------------------------------------ helpers
    def _project_or_raise(self, project_id: str) -> dict[str, Any]:
        project = self.db.get_project(project_id)
        if not project:
            raise NotFoundError(f"project {project_id} not found")
        return project

    @staticmethod
    def _suggest_name(asset: dict[str, Any]) -> str:
        stem = Path(asset.get("filename") or "pet").stem
        cleaned = "".join(ch if ch.isalnum() or ch in "-_ " else " " for ch in stem).strip()
        return f"{cleaned or 'Pet'} portrait"

    def build_project_summary(self, project_id: str) -> dict[str, Any]:
        project = self._project_or_raise(project_id)
        tree = self.list_revisions(project_id)
        return {
            "project_id": project["id"],
            "name": project["name"],
            "latest_revision_id": project.get("latest_revision_id"),
            "created_at": project["created_at"],
            "updated_at": project["updated_at"],
            "revisions": tree["revisions"],
        }


# ---------------------------------------------------------------------------
# Process-wide service accessor
# ---------------------------------------------------------------------------
_service: EmbroideryService | None = None


def set_service(service: EmbroideryService) -> EmbroideryService:
    global _service
    _service = service
    return service


def get_service(settings: Settings | None = None) -> EmbroideryService:
    global _service
    if _service is None:
        from app.config import get_settings

        _service = EmbroideryService(settings or get_settings())
    return _service
