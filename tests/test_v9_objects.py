"""Every generated .pes must be a file PE-DESIGN can edit as shapes, not just stitches."""

from __future__ import annotations

import io
import zipfile

import pytest
from fastapi.testclient import TestClient

from app import pes_v9
from app.pipeline import hybrid_pes
from scripts.audit_pes_pe_design import audit as pe_design_audit
from tests.test_api_and_mcp import wait_for_job

_REQUIRES_TEMPLATE = pytest.mark.skipif(
    pes_v9.template_path() is None and pes_v9.fill_template_path() is None,
    reason="PE-DESIGN v9 sample template not installed (set V9_TEMPLATE/V9_FILL_TEMPLATE or drop sample into data/templates/)",
)


def _design_from_bundle(
    payload: dict, client: TestClient, key: str = "download_url"
) -> tuple[bytes, list[str]]:
    url = payload.get(key) or payload.get("bundle_url") or payload.get("zip_url")
    assert url, payload
    response = client.get(url.replace("http://testserver", ""))
    assert response.status_code == 200, response.text
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    names = archive.namelist()
    pes = [n for n in names if n.endswith("/design.pes")] or [
        n for n in names if n.endswith(".pes") and "stitch-only" not in n
    ]
    assert pes, names
    return archive.read(pes[0]), names


@_REQUIRES_TEMPLATE
def test_generated_pes_carries_object_records(client: TestClient, photo_bytes: bytes):
    upload = client.post("/api/v1/uploads", files={"file": ("pet.png", photo_bytes, "image/png")})
    assert upload.status_code == 200, upload.text
    asset = upload.json()

    started = client.post(
        "/api/v1/projects",
        json={
            "image_source": asset["asset_id"],
            "generation_mode": "ai_flat_patch",
            "provider": "lk888",
            "style_preset": "flat_patch",
            "max_colors": 4,
            "width_mm": 55.0,
            "density_mm": 0.8,
            "hoop_size_mm": "150x150",
            "output_format": "pes",
            "thread_brand": "brother",
        },
    )
    assert started.status_code == 200, started.text
    data = started.json()
    job = wait_for_job(client, data["job_id"])
    assert job["status"] == "completed", job.get("error")

    # the download the studio links to straight from the job must be v9 too
    direct = client.get(job["embroidery_file_url"].replace("http://testserver", ""))
    assert direct.status_code == 200, direct.text
    assert direct.content[:8] == b"#PES0090", direct.content[:16]

    bundle = client.post(
        f"/api/v1/projects/{data['project_id']}/export",
        json={"revision_id": data["revision_id"], "formats": ["pes"]},
    )
    assert bundle.status_code == 200, bundle.text
    payload = bundle.json()
    raw, names = _design_from_bundle(payload, client)
    assert any(n.endswith("design.stitch-only.pes") for n in names), names

    # The container must be v9 so PE-DESIGN loads the object records.
    assert raw[:8] == b"#PES0090", raw[:16]
    # and it must still sew exactly what it shows
    assert len(raw) > 2000

    from pathlib import Path

    import tempfile

    from app import pes_v9

    with tempfile.TemporaryDirectory() as tmp:
        probe = Path(tmp) / "design.pes"
        probe.write_bytes(raw)
        assert pes_v9.looks_like_v9(probe)
        # Triple-compatible output: #PES0090 objects + real PEC + preserved ZZSVG001 SVG trailer
        assert hybrid_pes.has_payload(raw) is True
        if hybrid_pes.is_available():
            rust_report = hybrid_pes.audit_report(raw, hoop_mm=(150.0, 150.0))
            assert rust_report["passed"] is True, rust_report["gates"]
            assert rust_report["pes_format"] == "hybrid_v9"
            assert rust_report["pe_design_compat"] is True
            assert rust_report["zigzag_editable"] is True
        pe_report = pe_design_audit(probe, hoop_override=(150.0, 150.0))
        assert pe_report["passed"] is True, pe_report["errors"]

        # Verify every v9 object's +0x2E thread index resolves to a real region colour
        # (prevents colour-scrambling regressions when graft_pec rebuilds the thread table).
        import json as _json
        import struct as _struct
        import sys as _sys

        tools_root = Path(__file__).resolve().parents[1] / "tools" / "pes-objects"
        for sub in (tools_root, tools_root / "re8"):
            if str(sub) not in _sys.path:
                _sys.path.insert(0, str(sub))
        import split_elements_v2 as _se2
        import v9layout as _v9layout

        parsed = _se2.parse(str(probe))
        blob = parsed["data"]
        stop = parsed["elems"][0][0] - 2
        tt = _v9layout.locate_thread_table(blob, stop)
        assert tt is not None and tt["count"] >= 1
        tt_hexes = ["#" + r["rgb"].hex().upper() for r in tt["recs"]]

        bundle_url = payload.get("download_url") or payload.get("bundle_url") or payload.get("zip_url")
        archive = zipfile.ZipFile(io.BytesIO(client.get(bundle_url.replace("http://testserver", "")).content))
        reg_name = next(n for n in archive.namelist() if n.endswith("regions.json"))
        reg_doc = _json.loads(archive.read(reg_name).decode("utf-8"))
        valid_hexes = {r["thread_hex"].upper() for r in reg_doc.get("regions", [])}
        for _tag_off, body_off, _blen, _kind, cls in parsed["elems"]:
            if cls != "CEmbLine":
                continue
            cid = _struct.unpack_from("<H", blob, body_off + 0x2E)[0]
            fcid = _struct.unpack_from("<H", blob, body_off + 0x96)[0]
            outline_on = _struct.unpack_from("<H", blob, body_off + 0x2A)[0]
            outline_type = _struct.unpack_from("<H", blob, body_off + 0x2C)[0]
            fill_on = _struct.unpack_from("<H", blob, body_off + 0x66)[0]
            dens = _struct.unpack_from("<H", blob, body_off + 0x76)[0]
            ang = _struct.unpack_from("<H", blob, body_off + 0x94)[0]
            entry_seg = _struct.unpack_from("<H", blob, body_off + 0x134)[0]
            npts = _struct.unpack_from("<H", blob, body_off + 0x142)[0]
            assert 0 <= cid < len(tt_hexes), f"OOB outline color index {cid} vs {len(tt_hexes)}"
            assert 0 <= fcid < len(tt_hexes), f"OOB fill color index {fcid} vs {len(tt_hexes)}"
            assert tt_hexes[cid] in valid_hexes, f"outline color {tt_hexes[cid]} not in {valid_hexes}"
            assert tt_hexes[fcid] in valid_hexes, f"fill color {tt_hexes[fcid]} not in {valid_hexes}"
            # Default output emits EVERY region as pure Region Fill (+2A=0, +66=1)
            # so users edit all stitches uniformly in PE-DESIGN's Region Sew panel.
            assert outline_on == 0 and fill_on == 1, (
                f"expected default all-fill object (+2A=0, +66=1), got +2A={outline_on} +2C={outline_type} +66={fill_on}"
            )
            assert npts >= 4, f"degenerate polygon with only {npts} points"
            assert entry_seg < npts, f"entry segment {entry_seg} >= npts {npts}"
            assert 5 <= dens <= 100, f"unexpected fill density {dens}"
            assert 0 <= ang < 360, f"unexpected fill angle {ang}"

async def _mcp_export(settings, project_id: str, revision_id: str) -> dict:
    from app.mcp_server import create_mcp_server

    server = create_mcp_server(settings)
    result = await server.call_tool(
        "export_embroidery_bundle",
        {"project_id": project_id, "revision_id": revision_id, "formats": ["pes"]},
    )
    # FastMCP returns a CallToolResult whose content blocks carry JSON text.
    blocks = getattr(result, "content", None)
    if blocks is None and isinstance(result, tuple):
        blocks = result[0]
    if isinstance(result, dict):
        return result
    import json

    if blocks:
        return json.loads(blocks[0].text)
    return {}


@_REQUIRES_TEMPLATE
def test_mcp_export_also_yields_v9(settings, service, client: TestClient, photo_bytes: bytes):
    import asyncio

    upload = client.post("/api/v1/uploads", files={"file": ("pet.png", photo_bytes, "image/png")})
    asset = upload.json()
    started = client.post(
        "/api/v1/projects",
        json={
            "image_source": asset["asset_id"],
            "generation_mode": "ai_flat_patch",
            "provider": "lk888",
            "style_preset": "flat_patch",
            "max_colors": 3,
            "width_mm": 50.0,
            "density_mm": 0.9,
            "hoop_size_mm": "150x150",
            "output_format": "pes",
            "thread_brand": "brother",
        },
    )
    assert started.status_code == 200, started.text
    data = started.json()
    job = wait_for_job(client, data["job_id"])
    assert job["status"] == "completed", job.get("error")

    payload = asyncio.run(_mcp_export(settings, data["project_id"], data["revision_id"]))
    assert payload, payload
    raw, names = _design_from_bundle(payload, client)
    assert any(n.endswith("design.stitch-only.pes") for n in names), names
    assert raw[:8] == b"#PES0090", raw[:16]

def _new_project(client: TestClient, photo_bytes: bytes, colors: int = 3) -> dict:
    upload = client.post("/api/v1/uploads", files={"file": ("pet.png", photo_bytes, "image/png")})
    asset = upload.json()
    started = client.post(
        "/api/v1/projects",
        json={
            "image_source": asset["asset_id"],
            "generation_mode": "ai_flat_patch",
            "provider": "lk888",
            "style_preset": "flat_patch",
            "max_colors": colors,
            "width_mm": 50.0,
            "density_mm": 0.9,
            "hoop_size_mm": "150x150",
            "output_format": "pes",
            "thread_brand": "brother",
        },
    )
    assert started.status_code == 200, started.text
    data = started.json()
    job = wait_for_job(client, data["job_id"])
    assert job["status"] == "completed", job.get("error")
    return data


@_REQUIRES_TEMPLATE
def test_legacy_stitch_only_revision_is_upgraded_on_export(
    service, client: TestClient, photo_bytes: bytes
):
    data = _new_project(client, photo_bytes)
    rev_dir = service.revision_dir(data["project_id"], data["revision_id"])
    design = rev_dir / "design.pes"
    plain = rev_dir / "design.stitch-only.pes"
    assert plain.exists(), list(rev_dir.iterdir())

    # Pretend this revision was digitized before the object layer existed.
    design.write_bytes(plain.read_bytes())
    plain.unlink()
    assert design.read_bytes()[:8] != b"#PES0090"

    bundle = client.post(
        f"/api/v1/projects/{data['project_id']}/export",
        json={"revision_id": data["revision_id"], "formats": ["pes"]},
    )
    assert bundle.status_code == 200, bundle.text
    raw, names = _design_from_bundle(bundle.json(), client)
    assert raw[:8] == b"#PES0090", raw[:16]
    assert design.read_bytes()[:8] == b"#PES0090"
    assert any(n.endswith("design.stitch-only.pes") for n in names), names


def test_fresh_machine_without_template_degrades_gracefully_to_hybrid_v6(
    monkeypatch, client: TestClient, photo_bytes: bytes
):
    monkeypatch.setenv("V9_TEMPLATE", "/nonexistent-v9-template.pes")
    monkeypatch.setenv("V9_FILL_TEMPLATE", "/nonexistent-v9-fill-template.pes")
    data = _new_project(client, photo_bytes)
    bundle = client.post(
        f"/api/v1/projects/{data['project_id']}/export",
        json={"revision_id": data["revision_id"], "formats": ["pes"]},
    )
    assert bundle.status_code == 200, bundle.text
    raw, names = _design_from_bundle(bundle.json(), client)
    assert raw[:8] == b"#PES0060", raw[:16]
    assert any(n.endswith("design_editable.svg") for n in names), names
    if hybrid_pes.is_available():
        assert hybrid_pes.has_payload(raw) is True
        rust_report = hybrid_pes.audit_report(raw, hoop_mm=(150.0, 150.0))
        assert rust_report["passed"] is True, rust_report["gates"]

    health = client.get("/health")
    assert health.status_code == 200
    caps = health.json()["capabilities"]
    assert caps["pes_v9_objects"]["ready"] is False
    assert caps["pes_v9_objects"]["effective_mode"] == "none"
    assert caps["pes_v9_objects"]["template_found"] is False
    assert caps["pes_v9_objects"]["fill_template_found"] is False


def test_hole_splitting_and_routing_optimization_unit():
    import sys
    from pathlib import Path

    re9_dir = Path(__file__).resolve().parents[1] / "tools" / "pes-objects" / "re9"
    re8_dir = Path(__file__).resolve().parents[1] / "tools" / "pes-objects" / "re8"
    for p in (re9_dir, re8_dir):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))

    import build_v9_regions as bvr
    import region_geometry as rg

    # Square ring 20x20 mm with a 10x10 mm interior hole -> must split into >= 2 hole-free pieces
    outer = [(0.0, 0.0), (20.0, 0.0), (20.0, 20.0), (0.0, 20.0)]
    hole = [(5.0, 5.0), (15.0, 5.0), (15.0, 15.0), (5.0, 15.0)]
    grouped = bvr._group_outer_with_holes([outer, hole])
    assert len(grouped) == 1
    assert len(grouped[0][1]) == 1

    pieces, n_holes = bvr._split_polygon_with_holes(outer, [hole], min_hole_area_mm2=1.5)
    assert n_holes == 1
    assert len(pieces) >= 2
    # The center of the hole (10, 10) must NOT lie inside any split piece
    for piece in pieces:
        assert not bvr._point_in_poly((10.0, 10.0), piece)

    # Routing optimization: same-Z ping-pong colors should batch cleanly and cut travel distance
    def make_item(rid, z, role, color, cx, cy):
        r = rg.Region(
            region_id=rid,
            role=role,
            thread_hex=color,
            density_mm=0.4,
            angle_deg=0.0,
            z_layer=z,
            points=[(cx, cy), (cx + 1.0, cy), (cx + 1.0, cy + 1.0), (cx, cy + 1.0)],
        )
        pts = [(int(x * 10), int(y * 10)) for x, y in r.points]
        return (r, pts, 0)

    work = [
        make_item("a1", 2, "secondary_fill", "#AA0000", 0.0, 0.0),
        make_item("b1", 2, "secondary_fill", "#0000AA", 50.0, 0.0),
        make_item("a2", 2, "secondary_fill", "#AA0000", 2.0, 0.0),
        make_item("b2", 2, "secondary_fill", "#0000AA", 52.0, 0.0),
        make_item("top", 4, "fine_line", "#000000", 25.0, 0.0),
    ]
    ordered, stats = bvr._optimize_routing(work)
    assert ordered[-1][0].region_id == "top"  # Z-layer 4 strictly stays on top
    assert stats["switches_after"] < stats["switches_before"]
    assert stats["travel_after_mm"] < stats["travel_before_mm"]


@_REQUIRES_TEMPLATE
def test_force_reupgrade_rebuilds_existing_v9_preserving_stitch_backup(
    service, client: TestClient, photo_bytes: bytes
):
    data = _new_project(client, photo_bytes)
    rev_dir = service.revision_dir(data["project_id"], data["revision_id"])
    design = rev_dir / "design.pes"
    backup = rev_dir / "design.stitch-only.pes"
    assert pes_v9.looks_like_v9(design)
    assert backup.is_file() and not pes_v9.looks_like_v9(backup)
    backup_before = backup.read_bytes()

    assert pes_v9.convert(design, force=True) is True
    assert pes_v9.looks_like_v9(design)
    assert backup.read_bytes() == backup_before
    assert hybrid_pes.has_payload(design.read_bytes()) is True


def test_prompt_requests_outline_defaults_to_all_fill_and_respects_negation():
    # Default and negated prompts always stay in all-fill mode
    assert pes_v9.prompt_requests_outline() is False
    assert pes_v9.prompt_requests_outline("水彩绘本风，无勾边，纯平涂色块") is False
    assert pes_v9.prompt_requests_outline("不要描边，也不要任何外轮廓") is False
    assert pes_v9.prompt_requests_outline("outline-free pastel blocks, no dark outline") is False
    assert pes_v9.prompt_requests_outline("", "", style_preset="flat_patch") is False
    assert pes_v9.prompt_requests_outline("", "", style_preset="korean_soft") is False

    # Explicit outline / lineart prompts or minimal_lineart preset switch to outline mode
    assert pes_v9.prompt_requests_outline("给宠物加一圈黑色细勾边") is True
    assert pes_v9.prompt_requests_outline("", "眼睛周围加上深色描边") is True
    assert pes_v9.prompt_requests_outline("use a clean black running stitch outline") is True
    assert pes_v9.prompt_requests_outline("", "", style_preset="minimal_lineart") is True
    assert pes_v9.prompt_requests_outline("", "", stitch_style="contour") is True
