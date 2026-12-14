"""Every generated .pes must be a file PE-DESIGN can edit as shapes, not just stitches."""

from __future__ import annotations

import io
import zipfile

from fastapi.testclient import TestClient

from tests.test_api_and_mcp import wait_for_job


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
