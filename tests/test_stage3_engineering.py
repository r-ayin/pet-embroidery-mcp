"""Stage 3 engineered PES v6 compiler tests: physics fuses, monotone routing, SVG/PES layers & region_overrides."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pyembroidery as pe
import pytest
from PIL import Image, ImageDraw

from app.config import Settings
from app.models import ProjectConfig, RegionOverride
from app.pipeline.pes_writer import inspect_pes_v6_structure
from app.pipeline.stage2_quantize import quantize_image
from app.pipeline.stage3_digitize import digitize, inspect_stitch_file
from app.services import EmbroideryService


def _settings(tmp_path: Path) -> Settings:
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        lk888_api_key="test-key",
        allow_local_paths=True,
        allow_fallback_digitizer=True,
        working_size=384,
        zigzag_bin="definitely-not-installed-zigzag",
        public_base_url="http://testserver",
    )
    settings.ensure_directories()
    return settings


def _make_two_eared_cat(path: Path) -> Path:
    """Create a concave two-eared cat silhouette to verify zero cross-ear jumping & region split."""

    img = Image.new("RGB", (400, 400), "#FFFFFF")
    draw = ImageDraw.Draw(img)
    # Concave single-colour head + two tall ears (Sand)
    draw.polygon([(90, 200), (80, 40), (175, 130)], fill="#E8D5B7")
    draw.polygon([(310, 200), (320, 40), (225, 130)], fill="#E8D5B7")
    draw.ellipse([90, 120, 310, 340], fill="#E8D5B7")
    # Inner ears (Rose)
    draw.polygon([(105, 170), (100, 75), (155, 135)], fill="#D98880")
    draw.polygon([(295, 170), (300, 75), (245, 135)], fill="#D98880")
    # Eyes (Emerald + Black pupil + tiny Ivory catchlight)
    draw.ellipse([135, 190, 185, 240], fill="#229954")
    draw.ellipse([215, 190, 265, 240], fill="#229954")
    draw.ellipse([148, 202, 174, 228], fill="#000000")
    draw.ellipse([228, 202, 254, 228], fill="#000000")
    draw.ellipse([153, 207, 163, 217], fill="#FFF8E7")
    draw.ellipse([233, 207, 243, 217], fill="#FFF8E7")
    img.save(path)
    return path


def test_pes_v6_header_exact_rgb_and_zero_physical_fuse_violations(tmp_path: Path):
    src = _make_two_eared_cat(tmp_path / "cat.png")
    config = ProjectConfig(
        max_colors=5,
        min_region_px=30,
        thread_brand="brother",
        stitch_style="fill",
        outline_mode="satin_border",
        pull_comp_mm=0.30,
        underlay="auto",
        density_mm=0.45,
        width_mm=75.0,
        fabric_preset="cotton",
        hoop_size_mm="130x180",
        output_format="pes",
    )
    clean_png = tmp_path / "stage2_clean.png"
    s2 = quantize_image(source_path=src, output_path=clean_png, config=config, working_size=400)
    res = digitize(
        clean_png=clean_png,
        output_dir=tmp_path / "out",
        config=config,
        settings=_settings(tmp_path),
        palette=s2.colors,
        formats=["pes", "dst"],
        project_id="test_proj",
        revision_id="rev_1",
    )

    pes_path = res.stitch_paths["pes"]
    # 1. PES v6 signature (#PES0060) with structured per-region CSewSeg sections & exact RGB.
    pes_struct = inspect_pes_v6_structure(pes_path)
    assert pes_struct["valid"] is True
    assert pes_struct["version"] == "#PES0060"
    assert pes_struct["cembone_count"] == 1
    assert pes_struct["csewseg_sections"] >= len(res.regions)
    assert res.linter.metrics.pes_version == "#PES0060"
    assert res.linter.metrics.pes_sections == pes_struct["csewseg_sections"]
    assert res.linter.metrics.region_count == len(res.regions)

    pattern = pe.read(str(pes_path))
    assert pattern is not None
    hexes = {t.hex_color().lower() for t in pattern.threadlist}
    # Rose (#d98880) and Emerald Green (#229954) must NOT drift to PEC khaki/teal!
    assert "#d98880" in hexes, hexes
    assert "#229954" in hexes, hexes
    assert all(t.brand == "Brother" for t in pattern.threadlist)

    # 2. Physical fuses: ZERO micro-stitches (< 0.5 mm) and ZERO overlong stitches (> 7.0 mm).
    assert res.linter.metrics.micro_stitch_count == 0
    assert res.linter.metrics.long_stitch_count == 0
    assert res.linter.metrics.max_stitch_mm <= 7.01

    # 3. Concave two-eared head must NOT cause row-by-row cross-ear jump explosion!
    assert res.linter.metrics.jump_count <= 20, f"too many jumps: {res.linter.metrics.jump_count}"
    assert res.linter.passed is True, [w.model_dump() for w in res.linter.warnings]

    # 4. Layered editable SVG (Inkscape / Ink/Stitch native) & regions.json integrity.
    assert res.editable_svg_path and res.editable_svg_path.exists()
    assert res.regions_json_path and res.regions_json_path.exists()

    svg_root = ET.fromstring(res.editable_svg_path.read_text(encoding="utf-8"))
    ns = {
        "svg": "http://www.w3.org/2000/svg",
        "inkscape": "http://www.inkscape.org/namespaces/inkscape",
        "inkstitch": "http://inkstitch.org/namespace",
    }
    svg_layers = svg_root.findall("svg:g", ns)
    assert len(svg_layers) >= 4
    svg_paths = svg_root.findall(".//svg:path", ns)
    svg_region_ids = {p.attrib["id"] for p in svg_paths}

    regions_doc = json.loads(res.regions_json_path.read_text(encoding="utf-8"))
    assert regions_doc["total_regions"] == len(res.regions)
    assert regions_doc["enabled_regions"] == len(res.regions)
    # Every colour's distinct components (e.g. left ear & right ear Rose, left & right Emerald eyes, border) are separate!
    rose_regions = [r for r in regions_doc["regions"] if r["thread_code"] == "035"]
    assert len(rose_regions) == 2
    border_regions = [r for r in regions_doc["regions"] if r["role"] == "satin_border"]
    assert len(border_regions) >= 1
    assert {r["region_id"] for r in regions_doc["regions"]}.issubset(svg_region_ids)

    # 5. Worksheet matches sewing order & includes thread consumption + region index.
    html_text = res.worksheet_path.read_text(encoding="utf-8")
    assert "#PES0060" in html_text
    assert "家用机 600spm" in html_text
    assert "商用机 850spm" in html_text
    assert "实际施工换线顺序" in html_text
    assert "分色分块区域索引" in html_text
    ws_json = json.loads(res.worksheet_json_path.read_text(encoding="utf-8"))
    assert len(ws_json["threads"]) == len(pattern.threadlist)


def test_region_overrides_disable_recolor_and_retune_single_region(tmp_path: Path):
    src = _make_two_eared_cat(tmp_path / "cat.png")
    base_cfg = ProjectConfig(
        max_colors=5,
        min_region_px=30,
        thread_brand="brother",
        stitch_style="fill",
        outline_mode="satin_border",
        pull_comp_mm=0.30,
        density_mm=0.45,
        width_mm=75.0,
        hoop_size_mm="130x180",
    )
    clean_png = tmp_path / "stage2_clean.png"
    s2 = quantize_image(source_path=src, output_path=clean_png, config=base_cfg, working_size=400)
    base_res = digitize(
        clean_png=clean_png,
        output_dir=tmp_path / "base",
        config=base_cfg,
        settings=_settings(tmp_path),
        palette=s2.colors,
        formats=["pes"],
    )

    rose_regs = [r for r in base_res.regions if r["thread_code"] == "035"]
    border_regs = [r for r in base_res.regions if r["role"] == "satin_border"]
    assert len(rose_regs) == 2 and len(border_regs) >= 1

    # Disable border, recolor + rotate ONLY the first rose ear, leave second rose ear untouched!
    disabled_id = border_regs[0]["region_id"]
    recolored_id = rose_regs[0]["region_id"]
    untouched_id = rose_regs[1]["region_id"]

    tuned_cfg = base_cfg.merged(
        {
            "region_overrides": {
                disabled_id: RegionOverride(enabled=False),
                recolored_id: RegionOverride(
                    angle_deg=90.0,
                    density_mm=0.35,
                    thread_hex="#FF33AA",
                    thread_code="CUSTOM01",
                    thread_name="Neon Pink Ear",
                ),
            }
        }
    )
    tuned_res = digitize(
        clean_png=clean_png,
        output_dir=tmp_path / "tuned",
        config=tuned_cfg,
        settings=_settings(tmp_path),
        palette=s2.colors,
        formats=["pes"],
    )

    # All region IDs stay deterministic and invariant!
    assert {r["region_id"] for r in tuned_res.regions} == {r["region_id"] for r in base_res.regions}
    by_id = {r["region_id"]: r for r in tuned_res.regions}
    assert by_id[disabled_id]["enabled"] is False
    assert by_id[disabled_id]["stitch_count"] == 0
    assert by_id[recolored_id]["angle_deg"] == 90.0
    assert by_id[recolored_id]["density_mm"] == 0.35
    assert by_id[recolored_id]["thread_hex"].upper() == "#FF33AA"
    assert by_id[untouched_id]["thread_hex"].upper() == "#D98880"

    # Total stitches drop significantly because satin border was disabled.
    assert tuned_res.linter.metrics.stitch_count < base_res.linter.metrics.stitch_count

    # Custom thread colour appears in #PES0060 threadlist!
    pes_pat = pe.read(str(tuned_res.stitch_paths["pes"]))
    assert pes_pat is not None
    assert "#ff33aa" in {t.hex_color().lower() for t in pes_pat.threadlist}

    # SVG preserves disabled path with display:none and updated inkstitch:angle="90.0".
    svg_text = tuned_res.editable_svg_path.read_text(encoding="utf-8")
    assert "display:none" in svg_text
    assert 'inkstitch:angle="90.0"' in svg_text


@pytest.mark.asyncio
async def test_service_region_override_reuses_stage1_and_stage2_and_bundles_svg(
    service: EmbroideryService, photo_path: Path
):
    started = await service.start_project(
        image_source=str(photo_path),
        config=ProjectConfig(
            generation_mode="direct_posterize",
            max_colors=4,
            width_mm=65.0,
            density_mm=0.55,
            hoop_size_mm="150x150",
        ),
    )
    job1 = await service.run_job_now(started["job_id"])
    assert job1 and job1["status"] == "completed", job1
    detail1 = service.get_revision_detail(started["project_id"], started["revision_id"])
    assert detail1["editable_svg_url"]
    assert detail1["regions_json_url"]
    assert detail1["region_count"] >= 2

    regions_path = service.revision_dir(started["project_id"], started["revision_id"]) / "regions.json"
    first_rid = json.loads(regions_path.read_text(encoding="utf-8"))["regions"][0]["region_id"]

    # Revising only region_overrides must execute Stage 3 ONLY!
    queued2 = await service.revise_project(
        project_id=started["project_id"],
        base_revision_id=started["revision_id"],
        overrides={"region_overrides": {first_rid: {"angle_deg": 75.0}}},
    )
    assert queued2["stages_to_run"] == ["stage3"]
    assert queued2["stages_reused"] == ["stage2"]
    job2 = await service.run_job_now(queued2["job_id"])
    assert job2 and job2["status"] == "completed", job2

    # Export ZIP includes design_editable.svg and regions.json!
    exported = service.export_bundle(
        project_id=started["project_id"],
        revision_id=queued2["revision_id"],
        formats=["pes"],
    )
    assert "design_editable.svg" in exported["files"]
    assert "regions.json" in exported["files"]
    bundle_path = service.settings.exports_dir / exported["bundle_name"]
    with zipfile.ZipFile(bundle_path) as zf:
        names = zf.namelist()
        assert any(n.endswith("/design_editable.svg") for n in names)
        assert any(n.endswith("/regions.json") for n in names)


def test_knit_fabric_enforces_tighter_max_stitch_limit(tmp_path: Path):
    src = _make_two_eared_cat(tmp_path / "cat.png")
    config = ProjectConfig(
        max_colors=4,
        min_region_px=40,
        thread_brand="brother",
        stitch_style="fill",
        outline_mode="triple_run",
        pull_comp_mm=0.35,
        density_mm=0.50,
        width_mm=70.0,
        fabric_preset="knit",
        hoop_size_mm="130x180",
    )
    clean_png = tmp_path / "stage2_clean.png"
    s2 = quantize_image(source_path=src, output_path=clean_png, config=config, working_size=360)
    res = digitize(
        clean_png=clean_png,
        output_dir=tmp_path / "knit_out",
        config=config,
        settings=_settings(tmp_path),
        palette=s2.colors,
        formats=["pes"],
    )
    assert res.linter.metrics.micro_stitch_count == 0
    assert res.linter.metrics.max_stitch_mm <= 6.55


def test_linter_flags_synthetic_micro_and_long_stitch_hazards(tmp_path: Path):
    bad = pe.EmbPattern()
    bad.add_thread("#000000")
    bad.move_abs(0, 0)
    x = 0
    for _ in range(55):
        x += 2
        bad.stitch_abs(x, 0)
    bad.stitch_abs(x + 150, 0)
    bad.end()
    pes_path = tmp_path / "hazard.pes"
    pe.write_pes(bad, str(pes_path), {"version": 6})

    report, _ = inspect_stitch_file(pes_path, config=ProjectConfig(width_mm=50.0), engine="test")
    codes = {w.code for w in report.warnings}
    assert "micro_stitches" in codes
    assert "long_stitches" in codes
    assert report.passed is False
