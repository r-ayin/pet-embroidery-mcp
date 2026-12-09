"""Pydantic schemas shared by the REST API, the MCP tools and the pipeline."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

GenerationMode = Literal["ai_flat_patch", "ai_custom_prompt", "ai_planned", "direct_posterize"]
EditMode = Literal["from_raw", "refine_previous"]
ProviderName = Literal["auto", "lk888", "gemini", "openai", "fal"]
BgRemoval = Literal["auto_white", "rembg", "none"]
ThreadBrand = Literal["brother", "dmc", "madeira", "none"]
StitchStyle = Literal["fill", "ripple", "contour", "meander", "cross_stitch", "centre_line"]
OutlineMode = Literal["none", "single_run", "triple_run", "satin_border"]
Underlay = Literal["auto", "center", "edge", "none"]
FabricPreset = Literal["cotton", "knit", "cap", "fleece", "felt"]
OutputFormat = Literal["pes", "dst", "jef", "vp3", "exp"]
StageName = Literal["stage1", "stage2", "stage3"]

# Field groups used by the incremental revision planner.
STAGE1_FIELDS: tuple[str, ...] = (
    "generation_mode",
    "provider",
    "style_preset",
    "custom_prompt",
    "prompt_delta",
    "style_ref_asset_id",
    "edit_mode",
    "thread_plan",
    "auto_recommend",
)
STAGE2_FIELDS: tuple[str, ...] = (
    "max_colors",
    "min_region_px",
    "bg_removal",
    "thread_brand",
    "denoise_strength",
)
STAGE3_FIELDS: tuple[str, ...] = (
    "stitch_style",
    "outline_mode",
    "pull_comp_mm",
    "underlay",
    "density_mm",
    "width_mm",
    "auto_fit",
    "fabric_preset",
    "output_format",
    "hoop_size_mm",
    "region_overrides",
)


class RegionOverride(BaseModel):
    """Per-region or per-color override for non-destructive Stage-3 post-editing."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    angle_deg: float | None = Field(default=None, ge=0.0, lt=180.0)
    density_mm: float | None = Field(default=None, ge=0.2, le=1.5)
    pull_comp_mm: float | None = Field(default=None, ge=0.0, le=1.5)
    stitch_style: StitchStyle | None = None
    underlay: Underlay | None = None
    thread_hex: str | None = None
    thread_code: str | None = None
    thread_name: str | None = None
    z_layer: int | None = Field(default=None, ge=1, le=5)


class ProjectConfig(BaseModel):
    """Complete, serializable description of one embroidery revision.

    The three stages read disjoint field groups; the orchestrator uses the field
    groups above to decide the minimum amount of work to redo.
    """

    model_config = ConfigDict(extra="forbid")

    # Stage 1 - AI stylization
    generation_mode: GenerationMode = "ai_flat_patch"
    provider: ProviderName = "auto"
    style_preset: str = "korean_soft"
    custom_prompt: str = ""
    prompt_delta: str = ""
    style_ref_asset_id: str | None = None
    edit_mode: EditMode = "from_raw"
    # Stage 0 - automatic plan (generation_mode="ai_planned"). Derived from the photo;
    # locks Stage-1 palette and supplies recommended stitch settings.
    thread_plan: dict[str, Any] | None = None
    auto_recommend: bool = True

    # Stage 2 - deterministic quantization
    max_colors: int = Field(default=6, ge=2, le=12)
    min_region_px: int = Field(default=45, ge=2, le=5000)
    bg_removal: BgRemoval = "auto_white"
    thread_brand: ThreadBrand = "brother"
    denoise_strength: float = Field(default=0.75, ge=0.0, le=1.0)

    # Stage 3 - digitization
    stitch_style: StitchStyle = "fill"
    outline_mode: OutlineMode = "satin_border"
    pull_comp_mm: float = Field(default=0.3, ge=0.0, le=1.5)
    underlay: Underlay = "auto"
    density_mm: float = Field(default=0.4, ge=0.2, le=1.5)
    width_mm: float = Field(default=90.0, ge=20.0, le=300.0)
    auto_fit: bool = True
    fabric_preset: FabricPreset = "cotton"
    output_format: OutputFormat = "pes"
    hoop_size_mm: str = "100x100"
    region_overrides: dict[str, RegionOverride] = Field(default_factory=dict)

    @field_validator("hoop_size_mm")
    @classmethod
    def _validate_hoop(cls, value: str) -> str:
        raw = (value or "100x100").lower().replace(" ", "")
        try:
            width, height = raw.split("x", 1)
            if float(width) <= 0 or float(height) <= 0:
                raise ValueError
        except (ValueError, AttributeError) as exc:
            raise ValueError("hoop_size_mm must look like '100x100' (millimetres)") from exc
        return f"{float(width):g}x{float(height):g}"

    @field_validator("style_preset")
    @classmethod
    def _validate_preset(cls, value: str) -> str:
        # Imported lazily so models can be imported from any layer.
        from app.prompts.presets import STYLE_PRESETS

        if value not in STYLE_PRESETS:
            raise ValueError(f"unknown style_preset {value!r}; choose one of {sorted(STYLE_PRESETS)}")
        return value

    @property
    def hoop_size(self) -> tuple[float, float]:
        width, height = self.hoop_size_mm.split("x", 1)
        return float(width), float(height)

    def merged(self, overrides: dict[str, Any]) -> "ProjectConfig":
        clean = {k: v for k, v in overrides.items() if v is not None}
        if "region_overrides" in clean and isinstance(clean["region_overrides"], dict):
            incoming = clean["region_overrides"]
            if not incoming:
                clean["region_overrides"] = {}
            else:
                merged_regions = {k: v.model_dump() for k, v in self.region_overrides.items()}
                for rk, rv in incoming.items():
                    if rv is None:
                        merged_regions.pop(rk, None)
                    elif isinstance(rv, RegionOverride):
                        merged_regions[rk] = rv.model_dump()
                    else:
                        merged_regions[rk] = rv
                clean["region_overrides"] = merged_regions
        return ProjectConfig(**{**self.model_dump(), **clean})


def diff_configs(base: ProjectConfig | None, new: ProjectConfig) -> dict[str, dict[str, Any]]:
    """Return {field: {from, to}} for every value that changed (JSON-serializable)."""

    if base is None:
        return {}
    base_dump = base.model_dump()
    new_dump = new.model_dump()
    changed: dict[str, dict[str, Any]] = {}
    for name in ProjectConfig.model_fields:
        old = base_dump.get(name)
        cur = new_dump.get(name)
        if old != cur:
            changed[name] = {"from": old, "to": cur}
    return changed


class StagePlan(BaseModel):
    stages: list[StageName]
    reasons: list[str]
    changed_fields: dict[str, dict[str, Any]] = Field(default_factory=dict)
    reused_stages: list[StageName] = Field(default_factory=list)
    force_stage_from: str = "auto"


class ThreadColorEntry(BaseModel):
    cluster_hex: str
    thread_code: str | None = None
    thread_name: str | None = None
    thread_hex: str
    rgb: tuple[int, int, int] = (0, 0, 0)
    area_pct: float = 0.0
    lab_distance: float = 0.0
    pixel_count: int = 0


class LinterWarning(BaseModel):
    code: str
    severity: Literal["info", "warning", "error"] = "warning"
    message: str
    suggestion: str = ""


class LinterMetrics(BaseModel):
    stitch_count: int = 0
    color_changes: int = 0
    jump_count: int = 0
    trim_count: int = 0
    width_mm: float = 0.0
    height_mm: float = 0.0
    estimated_minutes: float = 0.0
    estimated_minutes_home: float = 0.0
    estimated_minutes_commercial: float = 0.0
    thread_colors: int = 0
    engine: str = "pyembroidery-fallback"
    pes_version: str = ""
    micro_stitch_count: int = 0
    short_stitch_count: int = 0
    long_stitch_count: int = 0
    max_stitch_mm: float = 0.0
    max_density_per_4mm2: int = 0
    top_thread_m: float = 0.0
    bobbin_thread_m: float = 0.0
    region_count: int = 0
    pes_sections: int = 0


class LinterReport(BaseModel):
    passed: bool = True
    metrics: LinterMetrics = Field(default_factory=LinterMetrics)
    warnings: list[LinterWarning] = Field(default_factory=list)
    hoop_size_mm: str = "100x100"
    visual_check: dict[str, Any] | None = None

    @property
    def warning_count(self) -> int:
        return len([w for w in self.warnings if w.severity in ("warning", "error")])


class StartProjectRequest(ProjectConfig):
    """REST body for POST /api/v1/projects (flat, Custom-GPT friendly)."""

    image_source: str = Field(..., description="asset_id, https URL, or local path when ALLOW_LOCAL_PATHS=true")
    note: str = ""
    name: str = ""

    def to_project_config(self) -> "ProjectConfig":
        payload = self.model_dump(exclude={"image_source", "note", "name"})
        return ProjectConfig(**payload)


class ReviseRequest(BaseModel):
    """REST body for POST /api/v1/projects/{project_id}/revisions. Only provided fields change."""

    model_config = ConfigDict(extra="forbid")

    base_revision_id: str = "latest"
    generation_mode: GenerationMode | None = None
    provider: ProviderName | None = None
    style_preset: str | None = None
    custom_prompt: str | None = None
    prompt_delta: str | None = None
    style_ref_asset_id: str | None = None
    edit_mode: EditMode | None = None
    max_colors: int | None = Field(default=None, ge=2, le=12)
    min_region_px: int | None = Field(default=None, ge=2, le=5000)
    bg_removal: BgRemoval | None = None
    thread_brand: ThreadBrand | None = None
    denoise_strength: float | None = Field(default=None, ge=0.0, le=1.0)
    stitch_style: StitchStyle | None = None
    outline_mode: OutlineMode | None = None
    pull_comp_mm: float | None = Field(default=None, ge=0.0, le=1.5)
    underlay: Underlay | None = None
    density_mm: float | None = Field(default=None, ge=0.2, le=1.5)
    width_mm: float | None = Field(default=None, ge=20.0, le=300.0)
    auto_fit: bool | None = None
    fabric_preset: FabricPreset | None = None
    output_format: OutputFormat | None = None
    hoop_size_mm: str | None = None
    region_overrides: dict[str, RegionOverride] | None = None
    force_stage_from: str = "auto"

    @field_validator("force_stage_from")
    @classmethod
    def _validate_force_stage(cls, value: str) -> str:
        normalized = (value or "auto").strip().lower()
        if normalized not in {"auto", "", "stage1", "stage2", "stage3", "1", "2", "3"}:
            raise ValueError("force_stage_from must be auto, stage1, stage2 or stage3")
        return normalized or "auto"

    def overrides(self) -> dict[str, Any]:
        payload = self.model_dump(exclude={"base_revision_id", "force_stage_from"}, exclude_none=True)
        return payload


class UploadSessionRequest(BaseModel):
    note: str = ""


class UploadSessionResponse(BaseModel):
    session_id: str
    upload_token: str
    upload_url: str
    studio_url: str
    expires_at: str
    note: str = ""
    widget_uri: str = "ui://widget/embroidery-studio.html"
    widget_url: str = ""
    upload_endpoint: str = ""


class AssetResponse(BaseModel):
    asset_id: str
    filename: str
    mime: str
    url: str
    width: int | None = None
    height: int | None = None
    created_at: str = ""


class StartProjectResponse(BaseModel):
    project_id: str
    revision_id: str
    job_id: str
    status: str = "queued"
    stages_planned: list[StageName] = Field(default_factory=list)
    original_url: str = ""
    message: str = ""


class ReviseResponse(BaseModel):
    project_id: str
    revision_id: str
    parent_revision_id: str
    job_id: str
    status: str = "queued"
    stages_to_run: list[StageName] = Field(default_factory=list)
    stages_reused: list[StageName] = Field(default_factory=list)
    changed_fields: dict[str, dict[str, Any]] = Field(default_factory=dict)
    reasons: list[str] = Field(default_factory=list)
    message: str = ""


class RevisionSummary(BaseModel):
    revision_id: str
    parent_revision_id: str | None = None
    seq: int = 0
    status: str = "queued"
    created_at: str = ""
    completed_at: str | None = None
    stages_executed: list[str] = Field(default_factory=list)
    stages_planned: list[str] = Field(default_factory=list)
    reused_from_revision_id: str | None = None
    changed_summary: dict[str, dict[str, Any]] = Field(default_factory=dict)
    stitch_count: int = 0
    color_changes: int = 0
    linter_warning_count: int = 0
    preview_url: str = ""
    stage1_art_url: str = ""
    stage2_clean_url: str = ""
    stitch_preview_url: str = ""
    embroidery_file_url: str = ""
    worksheet_url: str = ""
    format: str = "pes"
    error: str | None = None


class RevisionTree(BaseModel):
    project_id: str
    latest_revision_id: str | None = None
    revisions: list[RevisionSummary] = Field(default_factory=list)


class JobStatusResponse(BaseModel):
    job_id: str
    project_id: str
    revision_id: str
    kind: str = "create"
    status: str = "queued"
    stage: str = ""
    progress: int = 0
    message: str = ""
    error: str | None = None
    created_at: str = ""
    updated_at: str = ""
    result: dict[str, Any] | None = None


class ExportRequest(BaseModel):
    revision_id: str = "latest"
    formats: list[OutputFormat] = ["pes", "dst"]


class ExportResponse(BaseModel):
    project_id: str
    revision_id: str
    bundle_url: str
    bundle_name: str
    files: list[str] = Field(default_factory=list)
    formats: list[str] = Field(default_factory=list)


class ProviderInfo(BaseModel):
    id: str
    available: bool
    configured: bool
    model: str = ""
    note: str = ""
