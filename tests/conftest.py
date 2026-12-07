"""Shared pytest fixtures: deterministic synthetic pet photos and a temp service."""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.services import EmbroideryService, set_service


def make_pet_photo(size: int = 320, speck: bool = True) -> Image.Image:
    """A flat, poster-like pet portrait with a white background and a tiny speck."""

    image = Image.new("RGB", (size, size), "#FFFFFF")
    draw = ImageDraw.Draw(image)
    scale = size / 320.0

    def box(values):
        return [round(value * scale) for value in values]

    draw.ellipse(box([70, 92, 250, 272]), fill="#E08A3C")            # head
    draw.polygon([(84 * scale, 126 * scale), (66 * scale, 42 * scale), (142 * scale, 96 * scale)], fill="#B05A22")
    draw.polygon([(236 * scale, 126 * scale), (254 * scale, 42 * scale), (178 * scale, 96 * scale)], fill="#B05A22")
    draw.ellipse(box([112, 150, 148, 186]), fill="#6E8C3A")          # eyes
    draw.ellipse(box([172, 150, 208, 186]), fill="#6E8C3A")
    draw.ellipse(box([122, 158, 138, 174]), fill="#1B1B1B")
    draw.ellipse(box([182, 158, 198, 174]), fill="#1B1B1B")
    draw.ellipse(box([150, 198, 170, 218]), fill="#3A2A2A")          # nose
    draw.rounded_rectangle(box([102, 254, 218, 278]), radius=8 * scale, fill="#2E6FA8")  # collar
    if speck:
        draw.rectangle(box([10, 10, 13, 13]), fill="#7D3C98")        # 4x4 px speck, far from subject
    return image


def encode_png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        lk888_api_key="test-key",
        allow_local_paths=True,
        allow_fallback_digitizer=True,
        working_size=384,
        zigzag_bin="definitely-not-installed-zigzag",
        public_base_url="http://testserver",
        job_workers=2,
        api_auth_token="",
    )
    settings.ensure_directories()
    return settings


@pytest.fixture(autouse=True)
def fake_image_provider(monkeypatch):
    """Keep tests offline: replace the real lk888 call with a deterministic image."""

    from app.providers.base import StylizeResult
    from app.providers.lk888_provider import Lk888Provider

    def generate(self, request):
        return StylizeResult(
            image_bytes=encode_png(make_pet_photo(320)),
            provider="lk888",
            model=self.model,
            mime="image/png",
            meta={"width": 320, "height": 320},
            prompt=request.prompt,
        )

    monkeypatch.setattr(Lk888Provider, "generate", generate)


@pytest.fixture()
def service(settings: Settings) -> EmbroideryService:
    service = EmbroideryService(settings)
    set_service(service)
    return service


@pytest.fixture()
def photo_path(tmp_path: Path) -> Path:
    path = tmp_path / "pet.png"
    make_pet_photo().save(path)
    return path


@pytest.fixture()
def photo_bytes() -> bytes:
    return encode_png(make_pet_photo())


@pytest.fixture()
def client(service: EmbroideryService, settings: Settings):
    app = create_app(service=service, settings=settings)
    with TestClient(app) as test_client:
        yield test_client


def wait_for_job(client: TestClient, job_id: str, timeout: float = 45.0) -> dict:
    import time

    deadline = time.time() + timeout
    last = {}
    while time.time() < deadline:
        response = client.get("/api/v1/jobs/" + job_id)
        assert response.status_code == 200, response.text
        last = response.json()
        if last.get("status") in ("completed", "failed"):
            return last
        time.sleep(0.08)
    raise AssertionError("job did not finish in time: " + repr(last))
