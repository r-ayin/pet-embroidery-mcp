"""MCP server: 9 tools + the Apps SDK studio widget resource.

Supports both MCP SDK generations:
  * mcp >= 2.0  -> mcp.server.mcpserver.MCPServer (FastMCP renamed)
  * mcp 1.x     -> mcp.server.fastmcp.FastMCP
The HTTP transport is mounted by app.main at /mcp; STDIO is available through
'python -m app.mcp_server --stdio'.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path
from typing import Any

from app.config import Settings, configure_logging, get_settings
from app.models import ProjectConfig
from app.prompts.presets import GENERATION_MODES, PAINTERLY_DEFAULT_PROMPT, STYLE_PRESETS, compose_prompt
from app.providers import require_image_provider
from app.providers.base import ProviderUnavailable
from app.services import EmbroideryService, ServiceError, get_service, set_service

log = logging.getLogger(__name__)

MCP_INSTRUCTIONS = """Pet Photo to Embroidery turns a photo of a pet into machine-ready embroidery files.

MANDATORY ONBOARDING (before calling ANY tool on a user's first use):
- First call get_embroidery_setup_guide and read its "beginner_onboarding" block.
- BEFORE doing any work, introduce the project/MCP to the user in plain, beginner-friendly
  language. Assume the user knows NOTHING about embroidery, MCP, or this codebase. Cover, in order:
  (a) what this project/MCP is and what it does for them (one sentence + a simple analogy);
  (b) what software & services are involved (local Python server, the AI image service, the
      digitizer engine, viewers like ZigZag Studio / a browser, and the embroidery machine);
  (c) what input they must provide (a pet photo; optional style/colours/size) and what is already
      configured for them (image-provider key in local .env - never ask them to paste a key);
  (d) what they can adjust (style, colour count, stitch type, outline, density, size, thread brand,
      local edits, rollback);
  (e) what output they will get (artwork PNG, quantised PNG, stitch preview PNG, machine file
      PES/DST/etc., printable worksheet, ZIP bundle).
- Explain every technical term the first time it appears (thread colour, stitch, tatami, satin,
  jump stitch, colour change, PES, hoop). Never assume prior knowledge.

STYLE FIRST (before auto-planning / any generation):
- ALWAYS ask the user their style preference BEFORE running ai_planned or any generation.
- The DEFAULT style is korean_soft (韩系柔绘: gentle Korean stationery look, outline-free,
  identity-faithful). Present the available styles in plain language with what each looks like,
  recommend korean_soft as the default, and let the user pick or accept the default.
- Only after the user confirms a style (or accepts the default) proceed to plan/generate.

PER-STEP BEGINNER GUIDANCE (every step, not just the first):
- Before each tool call, say in one plain sentence what you are about to do and why.
- After each result, explain in plain words what it means and what the user can do next.
- When showing numbers (stitch count, colour changes, mm), translate them into everyday meaning
  (e.g. "about 13 minutes of sewing", "6 thread colours to load").

New-user setup:
0. The server ships with no bundled image-provider credentials and refuses to start unless at
   least one lk888/Gemini/OpenAI/fal key is configured in the local .env (gitignored). There is no
   offline or no-key fallback. Never ask the user to paste a key into chat.

Workflow:
1. Ask the user to upload a photo (create_upload_session gives a signed /studio URL) or pass an
   https URL / asset_id / local path as image_source.
2. Call start_embroidery_project. Prefer generation_mode="ai_planned" (auto thread/stitch planning,
   palette-locked generation, visual verification before output) with the confirmed style_preset
   (default korean_soft). Colour count / stitch settings are auto-recommended in this mode.
3. Poll get_job_status until status='completed'; show the preview URLs and summarise the linter
   report INCLUDING visual_check (colour fidelity + background cleanliness) in plain language.
4. For iteration call revise_embroidery_project with partial overrides. The response includes
   stages_to_run and stages_reused so you can tell the user whether paid AI generation was skipped.
   Use edit_mode='refine_previous' + prompt_delta for local edits ("make the collar blue"), and
   edit_mode='from_raw' when switching style presets.
5. Use list_project_revisions to compare revisions and roll back by branching from an earlier
   base_revision_id. Use export_embroidery_bundle to get a ZIP with multiple machine formats.
6. Use preview_embroidery_prompt to inspect the exact Stage-1 prompt (including custom_prompt
   and prompt_delta) before spending an AI call. It never calls the image model.

Never claim a preview exists before the job is completed. If a job fails, report the exact error
and suggest a concrete fix (for example reduce max_colors, change bg_removal, or install ZigZag).
If the visual gate rejects artwork, explain in plain words that the colours/background did not
match the plan and what will be retried.
"""

# ---------------------------------------------------------------------------
# SDK compatibility
# ---------------------------------------------------------------------------
def _server_class() -> tuple[type, int]:
    try:
        from mcp.server.mcpserver import MCPServer  # mcp >= 2

        return MCPServer, 2
    except ImportError:
        pass
    try:
        from mcp.server.fastmcp import FastMCP  # mcp 1.x

        return FastMCP, 1
    except ImportError as exc:  # pragma: no cover - dependency is declared
        try:
            from fastmcp import FastMCP  # standalone fallback

            return FastMCP, 1
        except ImportError:
            raise RuntimeError(
                "No usable MCP server class found. Install the official SDK: pip install 'mcp>=1.9'"
            ) from exc


def _widget_path(settings: Settings) -> Path:
    return settings.resolved_static_dir / "widget" / "embroidery-studio.html"


def _read_widget(settings: Settings) -> str:
    path = _widget_path(settings)
    if path.exists():
        return path.read_text(encoding="utf-8")
    return (
        "<!doctype html><html><body style='font-family:system-ui;padding:2rem'>"
        "<h1>Embroidery Studio widget missing</h1>"
        "<p>Expected static/widget/embroidery-studio.html in the project directory.</p>"
        "</body></html>"
    )


def _err(exc: Exception) -> dict[str, Any]:
    code = getattr(exc, "code", type(exc).__name__)
    status = getattr(exc, "status_code", 400)
    log.warning("MCP tool error: %s", exc)
    return {"ok": False, "error": str(exc), "code": code, "status_code": status}


# ---------------------------------------------------------------------------
# Server factory
# ---------------------------------------------------------------------------
def create_mcp_server(settings: Settings | None = None):
    """Build a fresh MCP server with all tools and the UI resource registered."""

    settings = settings or get_settings()
    ServerClass, generation = _server_class()
    if generation == 2:
        try:
            server = ServerClass("pet-embroidery-mcp", version="1.0.0", instructions=MCP_INSTRUCTIONS)
        except TypeError:
            server = ServerClass("pet-embroidery-mcp", instructions=MCP_INSTRUCTIONS)
    else:
        # FastMCP 1.x has no 'version' constructor argument, so set it afterwards.
        try:
            server = ServerClass(
                "pet-embroidery-mcp",
                instructions=MCP_INSTRUCTIONS,
                stateless_http=True,
                json_response=True,
                streamable_http_path="/",
            )
        except TypeError:
            server = ServerClass("pet-embroidery-mcp", instructions=MCP_INSTRUCTIONS)
        try:
            server.version = "1.0.0"
        except Exception:  # noqa: BLE001 - read-only settings object on some builds
            pass
    try:
        server._pet_embroidery_generation = generation
    except Exception:  # noqa: BLE001 - some server objects use slots
        pass

    # ------------------------------------------------------------- tool 1
    @server.tool()
    def list_style_presets_and_options() -> dict[str, Any]:
        """List every option accepted by this server before starting a project.

        Returns curated pet embroidery style presets (with their recommended colour
        count / stitch style), generation modes, configured image providers, stitch
        styles, outline modes, thread brands, fabric presets, supported file formats
        and numeric limits. Call this first when the user asks what is possible.
        """

        try:
            return {"ok": True, **get_service().describe_options()}
        except Exception as exc:  # noqa: BLE001
            return _err(exc)

    # ------------------------------------------------------------- tool 2
    @server.tool()
    def create_upload_session(note: str = "") -> dict[str, Any]:
        """Create a short-lived signed upload link for a local pet photo.

        Use this when the user has a photo on their phone/computer and cannot paste
        base64. Return the studio_url to the user: it opens the Embroidery Studio
        widget where they can drag-and-drop the image. The resulting asset_id can be
        passed to start_embroidery_project as image_source. The link expires (default
        1 hour) and only allows uploads, not other API calls.
        """

        try:
            return {"ok": True, **get_service().create_upload_session(note=note)}
        except Exception as exc:  # noqa: BLE001
            return _err(exc)

    # ------------------------------------------------------------- tool 3
    @server.tool()
    async def start_embroidery_project(
        image_source: str,
        generation_mode: str = "ai_flat_patch",
        style_preset: str = "korean_soft",
        custom_prompt: str = "",
        provider: str = "auto",
        max_colors: int = 6,
        stitch_style: str = "fill",
        outline_mode: str = "satin_border",
        output_format: str = "pes",
        width_mm: float = 90.0,
        auto_fit: bool = True,
        thread_brand: str = "brother",
        style_ref_source: str = "",
        bg_removal: str = "auto_white",
        min_region_px: int = 45,
        density_mm: float = 0.4,
        fabric_preset: str = "cotton",
        hoop_size_mm: str = "100x100",
    ) -> dict[str, Any]:
        """Start a new pet-to-embroidery project and queue asynchronous processing.

        image_source accepts: an asset_id from create_upload_session/uploads, an
        https:// image URL, or a local path when ALLOW_LOCAL_PATHS=true (STDIO mode).
        generation_mode: 'ai_flat_patch' (default), 'ai_custom_prompt', or
        'direct_posterize' (algorithmic posterization, no image-model call; the server still
        requires a configured provider key at startup).
        style_preset: one of flat_patch, minimal_lineart, vintage_badge, kawaii_chibi,
        painterly_thread_blocks. provider='auto' picks the first configured provider
        and requires a configured image-provider key at startup. style_ref_source optionally points to
        a second image whose style should be borrowed. For direct_posterize on a real
        photo, set bg_removal='rembg' (GrabCut fallback) and min_region_px around 45-80.
        density_mm, fabric_preset and hoop_size_mm are forwarded to digitization.

        Returns project_id, revision_id and job_id immediately. Poll get_job_status.
        """

        try:
            config = ProjectConfig(
                generation_mode=generation_mode,  # type: ignore[arg-type]
                style_preset=style_preset,
                custom_prompt=custom_prompt,
                provider=provider,  # type: ignore[arg-type]
                max_colors=max_colors,
                stitch_style=stitch_style,  # type: ignore[arg-type]
                outline_mode=outline_mode,  # type: ignore[arg-type]
                output_format=output_format,  # type: ignore[arg-type]
                width_mm=width_mm,
                auto_fit=auto_fit,
                thread_brand=thread_brand,  # type: ignore[arg-type]
                bg_removal=bg_removal,  # type: ignore[arg-type]
                min_region_px=min_region_px,
                density_mm=density_mm,
                fabric_preset=fabric_preset,  # type: ignore[arg-type]
                hoop_size_mm=hoop_size_mm,
            )
            result = await get_service().start_project(
                image_source=image_source,
                config=config,
                style_ref_source=style_ref_source,
            )
            return {"ok": True, **result}
        except Exception as exc:  # noqa: BLE001
            return _err(exc)

    # ------------------------------------------------------------- tool 4
    @server.tool()
    async def revise_embroidery_project(
        project_id: str,
        base_revision_id: str = "latest",
        generation_mode: str | None = None,
        style_preset: str | None = None,
        prompt_delta: str | None = None,
        edit_mode: str = "from_raw",
        provider: str | None = None,
        max_colors: int | None = None,
        min_region_px: int | None = None,
        bg_removal: str | None = None,
        thread_brand: str | None = None,
        stitch_style: str | None = None,
        outline_mode: str | None = None,
        pull_comp_mm: float | None = None,
        underlay: str | None = None,
        density_mm: float | None = None,
        width_mm: float | None = None,
        auto_fit: bool | None = None,
        fabric_preset: str | None = None,
        output_format: str | None = None,
        hoop_size_mm: str | None = None,
        region_overrides: dict[str, dict[str, Any]] | None = None,
        force_stage_from: str = "auto",
    ) -> dict[str, Any]:
        """Create a new revision with partial overrides, reusing cached pipeline stages.

        Compares the base revision config with the overrides and runs only what changed:
        - style/prompt/provider changes -> Stage 1+2+3 (new AI call)
        - max_colors / min_region_px / bg_removal / thread_brand / denoise_strength
          changes -> Stage 2+3 only (previous stage1_art.png is reused, no AI cost)
        - stitch_style / outline_mode / pull_comp_mm / underlay / density_mm / width_mm /
          fabric_preset / output_format / hoop_size_mm / region_overrides -> Stage 3 only
        - region_overrides accepts {region_id_or_color_key: {enabled, angle_deg, density_mm,
          pull_comp_mm, stitch_style, underlay, thread_hex, thread_code, thread_name, z_layer}}
          using IDs from regions.json (or 'color:035' for all regions of one thread code).
        - generation_mode='direct_posterize' skips Stage 1 entirely
        Use edit_mode='refine_previous' with prompt_delta for local edits such as
        'make the collar blue' or 'give the ears a sharper tip'. Use base_revision_id to
        branch from an older revision (rollback/compare). force_stage_from can override
        ('auto', 'stage1', 'stage2', 'stage3'). Returns stages_to_run and stages_reused.
        """

        overrides: dict[str, Any] = {}
        raw = {
            "generation_mode": generation_mode,
            "style_preset": style_preset,
            "prompt_delta": prompt_delta,
            "edit_mode": edit_mode if (prompt_delta or edit_mode != "from_raw") else None,
            "provider": provider,
            "max_colors": max_colors,
            "min_region_px": min_region_px,
            "bg_removal": bg_removal,
            "thread_brand": thread_brand,
            "stitch_style": stitch_style,
            "outline_mode": outline_mode,
            "pull_comp_mm": pull_comp_mm,
            "underlay": underlay,
            "density_mm": density_mm,
            "width_mm": width_mm,
            "auto_fit": auto_fit,
            "fabric_preset": fabric_preset,
            "output_format": output_format,
            "hoop_size_mm": hoop_size_mm,
            "region_overrides": region_overrides,
            "force_stage_from": force_stage_from,
        }
        overrides = {key: value for key, value in raw.items() if value is not None and key not in ("force_stage_from",)}
        try:
            result = await get_service().revise_project(
                project_id=project_id,
                base_revision_id=base_revision_id,
                overrides=overrides,
                force_stage_from=force_stage_from,
            )
            return {"ok": True, **result}
        except Exception as exc:  # noqa: BLE001
            return _err(exc)

    # ------------------------------------------------------------- tool 5
    @server.tool()
    def get_job_status(job_id: str) -> dict[str, Any]:
        """Return live job progress and, when completed, every deliverable.

        status is queued|running|completed|failed; stage is stage1|stage2|stage3|
        done|failed and progress is 0-100. On completion the response includes
        stage1_art_url, stage2_clean_url, stitch_preview_url, embroidery_file_url,
        worksheet_url, thread_palette, linter_report, stitch_stats, stages_executed
        and stages_reused. On failure the exact error is returned - report it verbatim
        and suggest a concrete fix.
        """

        try:
            return {"ok": True, **get_service().get_job_status(job_id)}
        except Exception as exc:  # noqa: BLE001
            return _err(exc)

    # ------------------------------------------------------------- tool 6
    @server.tool()
    def list_project_revisions(project_id: str) -> dict[str, Any]:
        """Return the full revision tree with previews and changed-parameter summaries.

        Each revision includes parent_revision_id, changed_summary, stages_executed,
        stitch_count, colour changes, linter warning count and preview URLs. Use this
        to compare revisions and to choose a base_revision_id for rollback or branching.
        """

        try:
            return {"ok": True, **get_service().list_revisions(project_id)}
        except Exception as exc:  # noqa: BLE001
            return _err(exc)

    # ------------------------------------------------------------- tool 7
    @server.tool()
    def export_embroidery_bundle(
        project_id: str,
        revision_id: str = "latest",
        formats: list[str] | None = None,
    ) -> dict[str, Any]:
        """Generate any missing stitch formats and return a downloadable ZIP.

        Reuses the revision's existing quantized artwork and stitch geometry; missing
        formats are converted with pyembroidery. The ZIP contains design.<fmt> files,
        stitch_preview.png, stage2_clean.png, worksheet.html, worksheet.json and
        metadata.json. formats defaults to ['pes', 'dst']; supported: pes, dst, jef,
        vp3, exp.
        """

        try:
            result = get_service().export_bundle(
                project_id=project_id,
                revision_id=revision_id,
                formats=formats or ["pes", "dst"],
            )
            return {"ok": True, **result}
        except Exception as exc:  # noqa: BLE001
            return _err(exc)

    # ------------------------------------------------------------- tool 8
    @server.tool()
    def get_embroidery_setup_guide() -> dict[str, Any]:
        """Return new-user onboarding, provider setup, secret policy and the default prompt.

        Call this before the first generation. The response intentionally contains no API keys.
        It tells the assistant how to guide a new user, how to configure an image provider, how
        to keep credentials out of GitHub, and shows the full current default prompt for the
        painterly thread-block style so the user can decide whether to change it.
        """

        try:
            from app import pes_v9
            from app.pipeline import hybrid_pes
            from app.pipeline.stage3_digitize import ZigZagAdapter

            svc = get_service()
            options = svc.describe_options()
            providers = options.get("providers", [])
            v9_stat = pes_v9.status(svc.settings)
            rust_ready = hybrid_pes.is_available()
            zigzag_ready = ZigZagAdapter(svc.settings).available
            any_provider_ready = any(bool(p.get("available")) for p in providers)
            return {
                "ok": True,
                "bundled_credentials": False,
                "environment_diagnostics": {
                    "provider_ready": any_provider_ready,
                    "rust_hybrid_pes_ready": rust_ready,
                    "zigzag_cli_ready": zigzag_ready,
                    "pes_v9_objects": v9_stat,
                    "fresh_machine_checklist": [
                        "1. 在项目根目录复制 .env.example 为 .env 并填入至少一个生图 Key（推荐 LK888_API_KEY）。",
                        "2. （可选，推荐）编译 Rust Hybrid PES 工具：cd rust && cargo build --release。",
                        "3. （可选，如需 PE-DESIGN 对象层）将正版 PE-DESIGN 的 StemAndCandlewick_Sample.pes 放到 data/templates/ 或在 .env 中设置 V9_TEMPLATE=/path/to/sample.pes。",
                        "4. 重启服务后查看 /health 的 capabilities 字段确认各项 ready=true。",
                    ],
                },
                "beginner_onboarding": {
                    "what_is_this": (
                        "这是一个『宠物照片 → 绣花文件』的本机服务。你给一张猫狗等宠物的照片，"
                        "它先把它画成适合刺绣的扁平色块画稿，再翻译成绣花机能读的针迹文件。"
                        "打个比方：像把照片先变成『填色画』，再变成『缝纫机走的路线图』。"
                        "MCP 是让 AI 助手能直接调用这套能力的接口；你只管说人话，助手来操作。"
                    ),
                    "software_and_services": [
                        "本机 Python 服务（FastAPI + MCP）：负责整条流水线，默认地址 http://127.0.0.1:8000。",
                        "AI 生图服务（默认 lk888 / tt-image-2.6，或 Gemini / OpenAI / fal）：把照片画成刺绣风画稿。",
                        "数字化引擎（内置工程化 pyembroidery，或可选 ZigZag CLI）：把色块画稿编译为精确线色 PES，并内嵌可编辑 SVG（ZZSVG001）。",
                        "PE-DESIGN 对象层升级（可选，需本机 PE-DESIGN 样本模板）：把 PES 升级为 #PES0090 含 CEmbLine 对象记录 + 真实 PEC + 内嵌 SVG 三合一容器。",
                        "查看与精修软件：PE-DESIGN NEXT（读 PES）、补丁版 ZigZag 或 Inkscape + Ink/Stitch（读 design_editable.svg 做全参数精修）、浏览器（看预览图/工单）。",
                    ],
                    "inputs_needed": [
                        "必填：一张宠物照片（本地路径 / 上传 / 网址均可）。",
                        "可选：风格（默认韩系柔绘 korean_soft）、色数、尺寸、线品牌、针法等；不填则自动推荐。",
                        (
                            "当前生图提供商已就绪，无需重复提供 Key；切勿把 Key 发进对话。"
                            if any_provider_ready
                            else "首次使用请先在项目根目录 .env 中填入至少一个生图提供商 Key 并重启服务。"
                        ),
                    ],
                    "adjustments": [
                        "风格：韩系柔绘(默认)/平涂布贴/极简线稿/复古徽章/可爱Q版/线绘色块。",
                        "颜色：色数 2-12、线品牌 Brother/DMC/Madeira（自动吸附真实线号）。",
                        "针法：填充/轮廓/十字绣等；轮廓：无/单线/三线/缎面；密度、尺寸、绣绷。",
                        "局部修改：『项圈改蓝色』或按 regions.json 里的 region_id 单独改某个区块的密度/角度/颜色；回滚：回到任意历史版本。",
                        "只改针线参数不重新生图、不扣费；改风格/提示词才重新生图。",
                    ],
                    "outputs": [
                        "画稿 PNG（AI 风格化）、量化稿 PNG（实际用的线色）。",
                        "针迹预览 PNG（从最终 PES 逆向解码渲染的真实走针效果）。",
                        "机器文件 PES/DST/JEF/VP3/EXP（检测到 PE-DESIGN 模板时自动输出 #PES0090 对象+PEC+SVG 三合一，否则输出 #PES0060+SVG）。",
                        "分层矢量工程文件 design_editable.svg（Inkscape + Ink/Stitch 原生全参数编辑）与 regions.json。",
                        "生产工单 worksheet.html（可打印，含线序/线号/尺寸/预计工时）及 ZIP 一键打包。",
                    ],
                    "default_style": "korean_soft",
                    "ask_style_first": True,
                    "glossary": {
                        "线色/线号": "绣线的颜色编号，如 Brother 038=杏色；机器按你穿的线绣，文件颜色只是提示。",
                        "针法": "针走的方式：填充=铺满色块，轮廓=只走边，十字绣=交叉小十字。",
                        "榻榻米": "一种蛇形铺满的填充针法，像榻榻米纹理。",
                        "缎面": "光滑粗边框针法，适合布贴边缘。",
                        "跳针": "针不绣、空移到下一处的次数；太多要剪线、易挂线。",
                        "换色": "绣到一半换另一种线色的次数；越少越省事。",
                        "PES": "Brother 绣花机读的文件格式；v6 能存精确颜色。",
                        "绣绷": "夹住布的框，尺寸如 100x100mm，设计不能超出。",
                    },
                },
                "provider_setup": {
                    "required_for_ai": True,
                    "summary": "必须配置至少一个生图提供商；没有 Key 服务拒绝启动，不存在离线或免费兜底。",
                    "no_key_fallback": "没有可用 Key 时服务启动失败；不会回落到离线占位，也不会静默生成。",
                    "auto_order": ["lk888", "gemini", "openai", "fal"],
                    "current": [
                        {"id": p.get("id"), "available": p.get("available"), "model": p.get("model"), "note": p.get("note")}
                        for p in providers
                    ],
                    "choose_one": "lk888 推荐，零 SDK；Gemini / OpenAI / fal 需要先安装可选 AI 依赖。",
                    "key_matrix": [
                        {
                            "provider": "lk888",
                            "required_env": ["LK888_API_KEY"],
                            "optional_env": ["LK888_IMAGE_MODEL（默认 tt-image-2.6）", "LK888_BASE_URL（默认 https://api.lk888.ai）", "LK888_TIMEOUT_S"],
                            "sdk": "无需额外 SDK",
                            "where": "lk888 账号控制台",
                            "cost": "按张计费",
                        },
                        {
                            "provider": "gemini",
                            "required_env": ["GEMINI_API_KEY"],
                            "optional_env": ["GEMINI_IMAGE_MODEL（默认 gemini-3.1-flash-image）"],
                            "sdk": "pip install -e '.[ai]'",
                            "where": "Google AI Studio",
                            "cost": "按 Google 计费",
                        },
                        {
                            "provider": "openai",
                            "required_env": ["OPENAI_API_KEY"],
                            "optional_env": ["OPENAI_IMAGE_MODEL（默认 gpt-image-2.5-flare）"],
                            "sdk": "pip install -e '.[ai]'",
                            "where": "OpenAI Platform",
                            "cost": "按 OpenAI 计费",
                        },
                        {
                            "provider": "fal",
                            "required_env": ["FAL_KEY"],
                            "optional_env": ["FAL_MODEL（默认 fal-ai/flux-pro/kontext）"],
                            "sdk": "pip install -e '.[ai]'",
                            "where": "fal.ai Dashboard",
                            "cost": "按 fal 计费",
                        },
                    ],
                    "env_template": "cp .env.example .env && chmod 600 .env\n\n# 方案 A：lk888（推荐，无需额外 SDK）\nLK888_API_KEY=在这里填你自己的 Key\nLK888_IMAGE_MODEL=tt-image-2.6\n\n# 方案 B：Gemini\n# GEMINI_API_KEY=在这里填你自己的 Key\n# GEMINI_IMAGE_MODEL=gemini-3.1-flash-image\n\n# 方案 C：OpenAI\n# OPENAI_API_KEY=在这里填你自己的 Key\n# OPENAI_IMAGE_MODEL=gpt-image-2.5-flare\n\n# 方案 D：fal\n# FAL_KEY=在这里填你自己的 Key\n# FAL_MODEL=fal-ai/flux-pro/kontext\n\n# 可选：仅公网部署时设置服务端鉴权\n# API_AUTH_TOKEN=用 openssl rand -hex 32 生成\n# UPLOAD_TOKEN_SECRET=可留空，默认复用 API_AUTH_TOKEN",
                    "install": "lk888 只需 pip install -e .；Gemini / OpenAI / fal 先执行 pip install -e '.[ai]'。",
                    "env_loading": "服务从项目根目录的 .env 读取配置；修改后必须重启服务。",
                    "verify": [
                        "重启服务后调用 get_embroidery_setup_guide 或 list_style_presets_and_options，确认目标 provider 的 available=true。",
                        "显式传 provider='lk888' 等名称时，如果未配置会返回 ProviderUnavailable，不会静默换模型。",
                        "provider='auto' 会按 lk888 → gemini → openai → fal 顺序选择；全部未配置时服务拒绝启动。",
                    ],
                    "troubleshooting": {
                        "401/403": "Key 错误、过期或无权限；重新生成并更新 .env，不要重试旧 Key。",
                        "402": "账户余额不足；充值或换 provider，不要连续重试。",
                        "ProviderUnavailable": "对应 Key 未填，或 Gemini/OpenAI/fal 的可选 SDK 未安装。",
                        "服务启动失败：No image provider configured": "四个 Key 都为空；检查 .env 是否在项目根目录、变量名和重启。",
                    },
                    "optional_server_keys": [
                        "API_AUTH_TOKEN：可选，保护 REST API 和 /mcp；不是生图 Key，公网部署时建议设置。",
                        "UPLOAD_TOKEN_SECRET：可选，签名上传链接的 HMAC 密钥；留空时复用 API_AUTH_TOKEN。",
                        "ALLOW_LOCAL_PATHS：可选，公网部署建议 false，避免读取服务器本地文件。",
                    ],
                    "instructions": "不要把密钥发到对话里；由用户本人在本机 .env 中填写，并把权限设为 600。",
                },
                "secret_policy": {
                    "env_file": ".env（已被 .gitignore 忽略，权限建议 600）",
                    "example_file": ".env.example 只保留空值/占位符",
                    "never_commit": ["LK888_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY", "FAL_KEY", "API_AUTH_TOKEN"],
                    "pre_push_check": "python scripts/check_no_secrets.py",
                    "git_rule": "不要执行 git add -f .env；不要把含密钥的 data/ 或 .env 推到 GitHub。",
                },
                "usage_steps": [
                    "1. 配置至少一个生图 Key；没有 Key 服务不会启动。",
                    "2. 用 create_upload_session 获取上传链接，或直接把图片路径/URL 作为 image_source。",
                    "3. 先调用 preview_embroidery_prompt 查看最终提示词（不扣费）。",
                    "4. 调用 start_embroidery_project，再轮询 get_job_status。",
                    "5. 用 revise_embroidery_project 做局部修改，用 export_embroidery_bundle 导出 ZIP。",
                ],
                "default_prompt": {
                    "applies_to": "painterly_thread_blocks，且 custom_prompt 留空、不是 refine_previous 时",
                    "characters": len(PAINTERLY_DEFAULT_PROMPT),
                    "text": PAINTERLY_DEFAULT_PROMPT,
                    "change_how": [
                        "全局修改：编辑 app/prompts/presets.py 中的 PAINTERLY_DEFAULT_PROMPT，然后重启服务。",
                        "单项目覆盖：调用 start_embroidery_project / revise_embroidery_project 时传入 custom_prompt，默认提示词不会混入。",
                        "关闭默认：把 PAINTERLY_DEFAULT_PROMPT 置为空字符串，或每次显式传 custom_prompt。",
                    ],
                    "ask_user": "这是当前默认提示词。要保留它，还是现在就修改？如果修改，告诉我新的身份/动作/风格要求，或直接给我一段完整提示词。",
                },
            }
        except Exception as exc:  # noqa: BLE001
            return _err(exc)

    # ------------------------------------------------------------- tool 9
    @server.tool()
    def preview_embroidery_prompt(
        style_preset: str = "flat_patch",
        generation_mode: str = "ai_flat_patch",
        custom_prompt: str = "",
        prompt_delta: str = "",
        edit_mode: str = "from_raw",
    ) -> dict[str, Any]:
        """Preview the exact Stage-1 prompt without calling an image provider.

        Use this to debug prompt wording before spending an AI call. Pass the same
        style_preset, generation_mode, custom_prompt, prompt_delta and edit_mode you
        would pass to start_embroidery_project or revise_embroidery_project. The
        response contains the fully composed prompt, its character count and the
        preset display name. painterly_thread_blocks automatically includes its
        default identity-lock / action-prediction prompt when custom_prompt is empty.
        direct_posterize returns an empty prompt and a note explaining that no image
        model is called.
        """

        try:
            if style_preset not in STYLE_PRESETS:
                raise ServiceError(
                    f"unknown style_preset {style_preset!r}; choose from {sorted(STYLE_PRESETS)}",
                    code="unknown_style_preset",
                    status_code=422,
                )
            if generation_mode not in GENERATION_MODES:
                raise ServiceError(
                    f"unknown generation_mode {generation_mode!r}; choose from {sorted(GENERATION_MODES)}",
                    code="unknown_generation_mode",
                    status_code=422,
                )
            if edit_mode not in ("from_raw", "refine_previous"):
                raise ServiceError(
                    f"unknown edit_mode {edit_mode!r}; choose from from_raw, refine_previous",
                    code="unknown_edit_mode",
                    status_code=422,
                )
            preset = STYLE_PRESETS[style_preset]
            if generation_mode == "direct_posterize":
                return {
                    "ok": True,
                    "style_preset": style_preset,
                    "style_name": preset.name_zh or preset.name,
                    "generation_mode": generation_mode,
                    "edit_mode": edit_mode,
                    "prompt": "",
                    "characters": 0,
                    "note": "direct_posterize 不调用图像模型；提示词不会发送给 AI。",
                }
            prompt = compose_prompt(
                preset=style_preset,
                custom_prompt=custom_prompt,
                prompt_delta=prompt_delta,
                edit_mode=edit_mode,
            )
            return {
                "ok": True,
                "style_preset": style_preset,
                "style_name": preset.name_zh or preset.name,
                "generation_mode": generation_mode,
                "edit_mode": edit_mode,
                "prompt": prompt,
                "characters": len(prompt),
                "note": "这是将发送给 Stage 1 图像提供商的完整提示词；没有调用模型。",
            }
        except Exception as exc:  # noqa: BLE001
            return _err(exc)

    # ----------------------------------------------------------- UI resource
    @server.resource(
        "ui://widget/embroidery-studio.html",
        name="刺绣工作室",
        description="拖拽上传宠物照片、查看预览、切换修订并下载绣花文件的交互式界面。",
        mime_type="text/html",
    )
    def embroidery_studio_widget() -> str:
        return _read_widget(settings)

    log.info("MCP server built with 9 tools (SDK generation %s)", generation)
    return server


# ---------------------------------------------------------------------------
# HTTP transport builder (mounted by FastAPI)
# ---------------------------------------------------------------------------
def build_streamable_http_app(server) -> Any:
    """Return a Starlette app speaking Streamable HTTP at '/'.

    The host is 0.0.0.0 so the SDK's localhost-only DNS-rebinding guard does not
    reject tunneled requests; deployments must therefore set API_AUTH_TOKEN.
    """

    generation = getattr(server, "_pet_embroidery_generation", 2)
    if generation == 2:
        return server.streamable_http_app(
            streamable_http_path="/",
            json_response=True,
            stateless_http=True,
            host="0.0.0.0",
        )
    return server.streamable_http_app()


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------
async def _run_stdio() -> None:
    settings = get_settings()
    service = EmbroideryService(settings)
    set_service(service)
    await service.start()
    server = create_mcp_server(settings)
    try:
        await server.run_stdio_async()
    finally:
        await service.stop()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Pet Photo to Embroidery MCP server")
    parser.add_argument("--stdio", action="store_true", help="run the MCP server over STDIO")
    parser.add_argument("--host", default=None, help="HTTP host (non-STDIO mode)")
    parser.add_argument("--port", type=int, default=None, help="HTTP port (non-STDIO mode)")
    args = parser.parse_args(argv)

    settings = get_settings()
    configure_logging(settings.log_level)
    try:
        require_image_provider(settings)
    except ProviderUnavailable as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc

    if args.stdio:
        asyncio.run(_run_stdio())
        return

    import uvicorn

    uvicorn.run(
        "app.main:create_app",
        factory=True,
        host=args.host or settings.host,
        port=args.port or settings.port,
        log_level=settings.log_level.lower(),
    )


if __name__ == "__main__":
    main()
