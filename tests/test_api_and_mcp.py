"""End-to-end FastAPI + Custom GPT Actions + MCP registration/auth tests."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pyembroidery as pe
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.mcp_server import create_mcp_server
from app.services import EmbroideryService, set_service
from tests.conftest import encode_png, make_pet_photo, wait_for_job

EXPECTED_TOOLS = {
    "list_style_presets_and_options",
    "create_upload_session",
    "start_embroidery_project",
    "revise_embroidery_project",
    "get_job_status",
    "list_project_revisions",
    "export_embroidery_bundle",
    "preview_embroidery_prompt",
    "get_embroidery_setup_guide",
}


def _relative(url: str) -> str:
    return url.replace("http://testserver", "")


def test_upload_start_revise_export_end_to_end(client: TestClient, photo_bytes: bytes, tmp_path: Path):
    upload = client.post(
        "/api/v1/uploads",
        files={"file": ("pet.png", photo_bytes, "image/png")},
    )
    assert upload.status_code == 200, upload.text
    asset = upload.json()
    assert asset["width"] and asset["height"]

    payload = {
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
    }
    started = client.post("/api/v1/projects", json=payload)
    assert started.status_code == 200, started.text
    data = started.json()
    assert data["stages_planned"] == ["stage1", "stage2", "stage3"]
    project_id = data["project_id"]
    revision_id = data["revision_id"]

    job = wait_for_job(client, data["job_id"])
    assert job["status"] == "completed", job.get("error")
    assert job["progress"] == 100
    assert job["stages_executed"] == ["stage1", "stage2", "stage3"]
    assert job["linter_report"]["metrics"]["stitch_count"] > 0
    assert job["thread_palette"]

    # Every advertised deliverable is actually served.
    for key in (
        "stage1_art_url",
        "stage2_clean_url",
        "stitch_preview_url",
        "embroidery_file_url",
        "worksheet_url",
    ):
        url = job.get(key)
        assert url, key
        response = client.get(_relative(url))
        assert response.status_code == 200, (key, response.text)
        assert len(response.content) > 100

    detail = client.get("/api/v1/projects/" + project_id + "/revisions/" + revision_id)
    assert detail.status_code == 200
    assert detail.json()["revision_id"] == revision_id
    assert detail.json()["linter_report"]["metrics"]["stitch_count"] == job["linter_report"]["metrics"]["stitch_count"]

    # Conversation turn 2: colour-count only -> Stage 1 must be reused.
    revised = client.post(
        "/api/v1/projects/" + project_id + "/revisions",
        json={"base_revision_id": revision_id, "max_colors": 6, "min_region_px": 55},
    )
    assert revised.status_code == 200, revised.text
    revision2 = revised.json()
    assert revision2["stages_to_run"] == ["stage2", "stage3"]
    assert revision2["stages_reused"] == ["stage1"]
    job2 = wait_for_job(client, revision2["job_id"])
    assert job2["status"] == "completed", job2.get("error")
    assert job2["stages_executed"] == ["stage2", "stage3"]
    assert job2["reused_from_revision_id"] == revision_id
    assert job2["stage1_art_url"] == job["stage1_art_url"]

    tree = client.get("/api/v1/projects/" + project_id + "/revisions")
    assert tree.status_code == 200
    assert [row["revision_id"] for row in tree.json()["revisions"]] == ["rev_1", "rev_2"]

    exported = client.post(
        "/api/v1/projects/" + project_id + "/export",
        json={"revision_id": "latest", "formats": ["pes", "dst", "jef"]},
    )
    assert exported.status_code == 200, exported.text
    bundle = exported.json()
    download = client.get(_relative(bundle["bundle_url"]))
    assert download.status_code == 200
    assert download.content[:2] == b"PK"

    archive_path = tmp_path / "bundle.zip"
    archive_path.write_bytes(download.content)
    with zipfile.ZipFile(archive_path) as archive:
        names = archive.namelist()
        assert any(name.endswith("/design.pes") for name in names)
        assert any(name.endswith("/design.dst") for name in names)
        assert any(name.endswith("/design.jef") for name in names)
        assert any(name.endswith("/stitch_preview.png") for name in names)
        assert any(name.endswith("/stage2_clean.png") for name in names)
        assert any(name.endswith("/worksheet.html") for name in names)
        assert any(name.endswith("/metadata.json") for name in names)
        pes_name = next(name for name in names if name.endswith("/design.pes"))
        pes_path = tmp_path / "design.pes"
        pes_path.write_bytes(archive.read(pes_name))
        meta_name = next(name for name in names if name.endswith("/metadata.json"))
        metadata = json.loads(archive.read(meta_name))
        assert metadata["thread_palette"]

    pattern = pe.read(str(pes_path))
    assert pattern is not None
    stitches = [stitch for stitch in pattern.stitches if stitch[2] == pe.STITCH]
    assert len(stitches) > 100

    worksheet = client.get(_relative(job2["worksheet_url"]))
    assert "宠物刺绣生产工单".encode("utf-8") in worksheet.content


def test_openapi_exposes_action_ready_endpoints(client: TestClient):
    schema = client.get("/openapi.json").json()
    paths = schema["paths"]
    assert "/api/v1/projects" in paths
    assert "/api/v1/projects/{project_id}/revisions" in paths
    assert "/api/v1/jobs/{job_id}" in paths
    assert "/api/v1/projects/{project_id}/export" in paths
    assert "/api/v1/uploads" in paths
    operation_ids = set()
    for path, methods in paths.items():
        for method, spec in methods.items():
            if method in ("get", "post") and "operationId" in spec:
                operation_ids.add(spec["operationId"])
    assert "start_project_api_v1_projects_post" in operation_ids


@pytest.mark.asyncio
async def test_mcp_registers_nine_tools_and_ui_resource(settings: Settings, service: EmbroideryService):
    server = create_mcp_server(settings)
    tools = await server.list_tools()
    names = {tool.name for tool in tools}
    assert names == EXPECTED_TOOLS
    for tool in tools:
        assert tool.description and len(tool.description) > 30

    resources = await server.list_resources()
    uris = {str(resource.uri) for resource in resources}
    assert "ui://widget/embroidery-studio.html" in uris
    resource = next(resource for resource in resources if str(resource.uri) == "ui://widget/embroidery-studio.html")
    assert resource.mime_type == "text/html"

    contents = await server.read_resource("ui://widget/embroidery-studio.html")
    html = contents[0].content
    assert len(html) > 30000
    assert "刺绣工作室" in html
    assert "/api/v1/projects" in html

    # Calling a real tool through the MCP surface returns structured JSON.
    result = await server.call_tool("list_style_presets_and_options", {})
    text = ""
    if isinstance(result, list) and result:
        text = getattr(result[0], "text", "")
    elif hasattr(result, "content") and result.content:
        text = getattr(result.content[0], "text", "")
    payload = json.loads(text)
    assert payload["ok"] is True
    assert {preset["id"] for preset in payload["style_presets"]} >= {
        "flat_patch", "minimal_lineart", "vintage_badge", "kawaii_chibi", "painterly_thread_blocks"
    }

    prompt_result = await server.call_tool(
        "preview_embroidery_prompt",
        {"style_preset": "flat_patch", "prompt_delta": "make the collar blue"},
    )
    prompt_text = ""
    if isinstance(prompt_result, list) and prompt_result:
        prompt_text = getattr(prompt_result[0], "text", "")
    elif hasattr(prompt_result, "content") and prompt_result.content:
        prompt_text = getattr(prompt_result.content[0], "text", "")
    prompt_payload = json.loads(prompt_text)
    assert prompt_payload["ok"] is True
    assert prompt_payload["style_name"] == "平涂布贴"
    assert "make the collar blue" in prompt_payload["prompt"]
    assert prompt_payload["characters"] > 100

    guide_result = await server.call_tool("get_embroidery_setup_guide", {})
    guide_text = ""
    if isinstance(guide_result, list) and guide_result:
        guide_text = getattr(guide_result[0], "text", "")
    elif hasattr(guide_result, "content") and guide_result.content:
        guide_text = getattr(guide_result.content[0], "text", "")
    guide_payload = json.loads(guide_text)
    assert guide_payload["ok"] is True
    assert guide_payload["bundled_credentials"] is False
    assert "IDENTITY LOCK" in guide_payload["default_prompt"]["text"]
    assert ".env" in guide_payload["secret_policy"]["env_file"]
    matrix = guide_payload["provider_setup"]["key_matrix"]
    assert {row["provider"] for row in matrix} == {"lk888", "gemini", "openai", "fal"}
    assert matrix[0]["required_env"] == ["LK888_API_KEY"]
    assert "LK888_API_KEY" in guide_payload["provider_setup"]["env_template"]


def test_service_refuses_to_start_without_image_provider(tmp_path: Path):
    from app.config import Settings
    from app.providers.base import ProviderUnavailable
    from app.services import EmbroideryService

    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        allow_local_paths=True,
        allow_fallback_digitizer=True,
        public_base_url="http://testserver",
    )
    settings.ensure_directories()
    with pytest.raises(ProviderUnavailable):
        EmbroideryService(settings)


def test_mcp_streamable_http_handshake(tmp_path: Path):
    settings = Settings(
        data_dir=tmp_path / "data",
        allow_fallback_digitizer=True,
        working_size=320,
        zigzag_bin="definitely-not-installed-zigzag",
        public_base_url="http://testserver",
        api_auth_token="",
    )
    settings.ensure_directories()
    service = EmbroideryService(settings)
    app = create_app(service=service, settings=settings)
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    with TestClient(app) as client:
        init = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "pytest", "version": "0"},
            },
        }
        response = client.post("/mcp", json=init, headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["result"]["serverInfo"]["name"] == "pet-embroidery-mcp"

        listed = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            headers=headers,
        )
        assert listed.status_code == 200
        names = {tool["name"] for tool in listed.json()["result"]["tools"]}
        assert names == EXPECTED_TOOLS

        resource = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "resources/read",
                "params": {"uri": "ui://widget/embroidery-studio.html"},
            },
            headers=headers,
        )
        assert resource.status_code == 200
        assert "刺绣工作室" in resource.text
        assert client.get("/studio").status_code == 200


def test_bearer_auth_and_signed_upload_token(tmp_path: Path, photo_bytes: bytes):
    settings = Settings(
        data_dir=tmp_path / "data",
        allow_fallback_digitizer=True,
        working_size=320,
        zigzag_bin="definitely-not-installed-zigzag",
        public_base_url="http://testserver",
        api_auth_token="super-secret-token",
    )
    settings.ensure_directories()
    service = EmbroideryService(settings)
    app = create_app(service=service, settings=settings)
    auth = {"Authorization": "Bearer super-secret-token"}
    with TestClient(app) as client:
        assert client.get("/api/v1/presets").status_code == 401
        assert client.get("/api/v1/presets", headers=auth).status_code == 200

        session = client.post("/api/v1/upload-sessions", json={"note": "test"}, headers=auth)
        assert session.status_code == 200, session.text
        token = session.json()["upload_token"]
        assert "upload_token=" in session.json()["studio_url"]

        # Signed token alone is enough for uploads (remote ChatGPT users have no bearer).
        ok_upload = client.post(
            "/api/v1/uploads",
            files={"file": ("pet.png", photo_bytes, "image/png")},
            data={"upload_token": token},
        )
        assert ok_upload.status_code == 200, ok_upload.text

        denied_upload = client.post(
            "/api/v1/uploads",
            files={"file": ("pet.png", photo_bytes, "image/png")},
        )
        assert denied_upload.status_code == 401

        # The MCP endpoint is protected too.
        init = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "pytest", "version": "0"},
            },
        }
        mcp_headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
        assert client.post("/mcp", json=init, headers=mcp_headers).status_code == 401
        allowed = client.post("/mcp", json=init, headers={**mcp_headers, **auth})
        assert allowed.status_code == 200


def test_bad_upload_and_missing_project_errors(client: TestClient):
    bad = client.post(
        "/api/v1/uploads",
        files={"file": ("not-an-image.txt", b"hello", "text/plain")},
    )
    assert bad.status_code == 400
    assert bad.json()["code"] == "invalid_image"

    missing = client.get("/api/v1/jobs/does-not-exist")
    assert missing.status_code == 404
    assert missing.json()["code"] == "not_found"

    # The files endpoint must never expose the SQLite database or arbitrary DATA_DIR files.
    private = client.get("/files/embroidery.sqlite3")
    assert private.status_code == 404
    disguised = client.get("/files/assets/../embroidery.sqlite3")
    assert disguised.status_code == 404
    arbitrary = client.get("/files/../../etc/passwd")
    assert arbitrary.status_code in (404, 400)


def test_protect_files_requires_bearer_when_enabled(tmp_path):
    settings = Settings(
        data_dir=tmp_path / "data",
        gemini_api_key="test-gemini",
        allow_fallback_digitizer=True,
        working_size=320,
        zigzag_bin="definitely-not-installed-zigzag",
        public_base_url="http://testserver",
        api_auth_token="super-secret-token",
        protect_files=True,
    )
    settings.ensure_directories()
    service = EmbroideryService(settings)
    app = create_app(service=service, settings=settings)
    with TestClient(app) as client:
        assert client.get("/files/assets/missing.png").status_code == 401
        resp = client.get("/files/assets/missing.png", headers={"Authorization": "Bearer super-secret-token"})
        assert resp.status_code == 404


def test_rate_limiting_api_and_generate_buckets(tmp_path: Path):
    settings = Settings(
        data_dir=tmp_path / "data",
        gemini_api_key="test-gemini",
        allow_fallback_digitizer=True,
        working_size=320,
        zigzag_bin="definitely-not-installed-zigzag",
        public_base_url="http://testserver",
        api_auth_token="",
        rate_limit_api_per_min=3,
        rate_limit_generate_per_min=1,
    )
    settings.ensure_directories()
    service = EmbroideryService(settings)
    app = create_app(service=service, settings=settings)
    with TestClient(app) as client:
        # /health is exempt from rate limiting and exposes configured limits
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["capabilities"]["rate_limit"] == {
            "generate_per_min": 1,
            "api_per_min": 3,
        }

        # General API bucket allows 3 requests per client IP, blocks the 4th with 429
        ip_a = {"X-Forwarded-For": "203.0.113.10"}
        for _ in range(3):
            r = client.get("/api/v1/presets", headers=ip_a)
            assert r.status_code == 200
            assert r.headers["X-RateLimit-Limit"] == "3"
        blocked = client.get("/api/v1/presets", headers=ip_a)
        assert blocked.status_code == 429
        assert blocked.json()["code"] == "rate_limited"
        assert blocked.json()["bucket"] == "api"
        assert int(blocked.headers["Retry-After"]) >= 1

        # Separate client IP gets its own independent quota and generate bucket
        ip_b = {"X-Forwarded-For": "203.0.113.20"}
        first_gen = client.post("/api/v1/projects", json={}, headers=ip_b)
        assert first_gen.status_code == 422  # consumed generate slot, validation error
        second_gen = client.post("/api/v1/projects", json={}, headers=ip_b)
        assert second_gen.status_code == 429
        assert second_gen.json()["bucket"] == "generate"
        assert int(second_gen.headers["Retry-After"]) >= 1
