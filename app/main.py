"""FastAPI application: MCP Streamable HTTP at /mcp, Custom GPT Actions API, files and studio."""

from __future__ import annotations

import asyncio
from collections import deque
import hmac
import logging
import math
import mimetypes
import sys
import time
from contextlib import asynccontextmanager
from pathlib import PurePosixPath
from typing import Any

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from starlette.responses import Response

from app.config import Settings, configure_logging, get_settings
from app.mcp_server import build_streamable_http_app, create_mcp_server
from app.providers import require_image_provider
from app.providers.base import ProviderUnavailable
from app.models import (
    AssetResponse,
    ExportRequest,
    ExportResponse,
    ReviseRequest,
    StartProjectRequest,
    UploadSessionRequest,
    UploadSessionResponse,
)
from app.services import EmbroideryService, ServiceError, set_service

log = logging.getLogger(__name__)

LANDING_HTML = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>宠物照片转刺绣</title>
<style>
  body{margin:0;min-height:100vh;display:grid;place-items:center;background:#f1e8d8;color:#2c261f;
       font:16px/1.6 "Segoe UI",system-ui,sans-serif}
  main{max-width:620px;padding:44px 48px;background:#fbf7ef;box-shadow:0 18px 50px #0002;border-radius:10px}
  h1{margin:0 0 4px;font-size:30px;letter-spacing:.02em}
  p.sub{margin:0 0 24px;color:#7a6a58}
  a.btn{display:inline-block;margin:6px 8px 6px 0;padding:11px 18px;border-radius:6px;text-decoration:none;
        background:#a3542c;color:#fff;font-weight:600}
  a.secondary{background:#2f4a3c}
  code{background:#efe5d4;padding:2px 5px;border-radius:3px}
  ul{padding-left:18px}
</style></head><body><main>
<h1>宠物照片转刺绣</h1>
<p class="sub">本地优先 MCP 服务 · ChatGPT Apps SDK 小组件 · Custom GPT Actions</p>
<p><a class="btn" href="/studio">打开刺绣工作室</a>
<a class="btn secondary" href="/docs">API 文档</a></p>
<ul>
  <li>MCP Streamable HTTP：<code>POST /mcp</code></li>
  <li>REST + OpenAPI 导入：<code>/api/v1/*</code> 与 <code>/openapi.json</code></li>
  <li>健康检查：<code>/health</code></li>
</ul>
</body></html>"""


def _resolve_public_base(request: Request, settings: Settings) -> str:
    local_prefixes = ("http://127.0.0.1", "http://localhost", "https://127.0.0.1", "https://localhost")
    if settings.public_base_url and not settings.public_base_url.startswith(local_prefixes):
        return settings.base_url
    return str(request.base_url).rstrip("/")


class _SlidingWindowLimiter:
    """In-memory per-client 60-second sliding-window rate limiter."""

    def __init__(self, window_s: float = 60.0) -> None:
        self.window_s = window_s
        self._hits: dict[tuple[str, str], deque[float]] = {}

    def check(self, bucket: str, client_key: str, limit: int) -> tuple[bool, int, int]:
        """Return (allowed, remaining, retry_after_s)."""
        if limit <= 0:
            return True, 0, 0
        now = time.monotonic()
        cutoff = now - self.window_s
        key = (bucket, client_key)
        q = self._hits.get(key)
        if q is None:
            q = deque()
            self._hits[key] = q
        while q and q[0] <= cutoff:
            q.popleft()
        if len(q) >= limit:
            retry_after = max(1, int(math.ceil(q[0] + self.window_s - now)))
            return False, 0, retry_after
        q.append(now)
        # Opportunistically prune idle keys to bound memory
        if len(self._hits) > 2048:
            stale = [k for k, dq in self._hits.items() if not dq or dq[-1] <= cutoff]
            for k in stale:
                self._hits.pop(k, None)
        return True, max(0, limit - len(q)), 0


def _client_key(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for", "").strip()
    if xff:
        first = xff.split(",")[0].strip()
        if first:
            return first
    xri = request.headers.get("x-real-ip", "").strip()
    if xri:
        return xri
    if request.client and request.client.host:
        return request.client.host
    return "local"


def create_app(service: EmbroideryService | None = None, settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    service = service or EmbroideryService(settings)
    set_service(service)

    mcp_server = create_mcp_server(settings)
    mcp_http_app = build_streamable_http_app(mcp_server)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        await service.start()
        try:
            async with mcp_http_app.router.lifespan_context(mcp_http_app):
                yield
        finally:
            await service.stop()

    app = FastAPI(
        title="宠物照片转刺绣 API",
        version="1.0.0",
        description=(
            "把宠物照片转换成可直接上机的刺绣文件。REST 端点与 9 个 MCP 工具一一对应，"
            "Custom GPT 可以直接导入 /openapi.json 作为 Actions。"
        ),
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=False if settings.cors_origin_list == ["*"] else True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["Content-Disposition"],
    )

    # ------------------------------------------------------------ middleware
    @app.middleware("http")
    async def mcp_trailing_slash(request: Request, call_next):
        # Mount("/mcp", ...) would answer POST /mcp with a 307 to /mcp/, which some
        # MCP clients do not replay. Rewrite internally instead of redirecting.
        if request.url.path == "/mcp":
            request.scope["path"] = "/mcp/"
            request.scope["raw_path"] = b"/mcp/"
        return await call_next(request)

    @app.middleware("http")
    async def bearer_auth(request: Request, call_next):
        if request.method == "OPTIONS":
            # Let CORS answer browser preflights; preflights never carry credentials.
            return await call_next(request)
        path = request.url.path
        protected = (
            path == "/mcp"
            or path.startswith("/mcp/")
            or path.startswith("/api/v1/")
            or (settings.protect_files and path.startswith("/files/"))
        )
        # Uploads have their own either-bearer-or-signed-token check in the endpoint.
        if settings.auth_enabled() and protected and not path.startswith("/api/v1/uploads"):
            supplied = ""
            header = request.headers.get("authorization", "")
            if header.lower().startswith("bearer "):
                supplied = header[7:].strip()
            supplied = supplied or request.headers.get("x-api-key", "").strip()
            if not supplied or not hmac.compare_digest(supplied, settings.api_auth_token):
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Invalid or missing bearer token", "code": "unauthorized"},
                    headers={"WWW-Authenticate": "Bearer"},
                )
        return await call_next(request)

    limiter = _SlidingWindowLimiter(window_s=60.0)

    @app.middleware("http")
    async def rate_limit(request: Request, call_next):
        if request.method == "OPTIONS":
            return await call_next(request)
        path = request.url.path
        is_api = path == "/mcp" or path.startswith("/mcp/") or path.startswith("/api/v1/")
        if not is_api:
            return await call_next(request)

        key = _client_key(request)
        is_generate = request.method == "POST" and (
            path == "/api/v1/projects"
            or (path.startswith("/api/v1/projects/") and path.endswith("/revisions"))
        )
        if is_generate and settings.rate_limit_generate_per_min > 0:
            allowed, _rem, retry_after = limiter.check(
                "generate", key, settings.rate_limit_generate_per_min
            )
            if not allowed:
                return JSONResponse(
                    status_code=429,
                    content={
                        "detail": (
                            f"Generation rate limit exceeded "
                            f"({settings.rate_limit_generate_per_min}/min). Retry in {retry_after}s."
                        ),
                        "code": "rate_limited",
                        "bucket": "generate",
                        "retry_after_s": retry_after,
                    },
                    headers={
                        "Retry-After": str(retry_after),
                        "X-RateLimit-Limit": str(settings.rate_limit_generate_per_min),
                        "X-RateLimit-Remaining": "0",
                    },
                )

        if settings.rate_limit_api_per_min > 0:
            allowed, remaining, retry_after = limiter.check(
                "api", key, settings.rate_limit_api_per_min
            )
            if not allowed:
                return JSONResponse(
                    status_code=429,
                    content={
                        "detail": (
                            f"API rate limit exceeded "
                            f"({settings.rate_limit_api_per_min}/min). Retry in {retry_after}s."
                        ),
                        "code": "rate_limited",
                        "bucket": "api",
                        "retry_after_s": retry_after,
                    },
                    headers={
                        "Retry-After": str(retry_after),
                        "X-RateLimit-Limit": str(settings.rate_limit_api_per_min),
                        "X-RateLimit-Remaining": "0",
                    },
                )
            response = await call_next(request)
            response.headers["X-RateLimit-Limit"] = str(settings.rate_limit_api_per_min)
            response.headers["X-RateLimit-Remaining"] = str(remaining)
            return response

        return await call_next(request)

    # -------------------------------------------------------------- handlers
    @app.exception_handler(ServiceError)
    async def service_error_handler(_: Request, exc: ServiceError):
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": str(exc), "code": exc.code},
        )

    # ------------------------------------------------------------------ root
    @app.get("/", include_in_schema=False)
    async def landing() -> HTMLResponse:
        return HTMLResponse(LANDING_HTML)

    @app.get("/health", tags=["meta"])
    async def health() -> dict[str, Any]:
        from app import pes_v9
        from app.pipeline import hybrid_pes

        return {
            "status": "ok",
            "service": settings.app_name,
            "version": "1.0.0",
            "auth_enabled": settings.auth_enabled(),
            "data_dir": str(settings.resolved_data_dir),
            "mcp": "/mcp",
            "capabilities": {
                "hybrid_pes_rust": hybrid_pes.is_available(),
                "pes_v9_objects": pes_v9.status(settings),
                "rate_limit": {
                    "generate_per_min": settings.rate_limit_generate_per_min,
                    "api_per_min": settings.rate_limit_api_per_min,
                },
            },
        }

    # ----------------------------------------------------------------- studio
    @app.get("/studio", include_in_schema=False)
    async def studio() -> Response:
        widget = settings.resolved_static_dir / "widget" / "embroidery-studio.html"
        if not widget.exists():
            return HTMLResponse("<h1>Studio widget not found</h1>", status_code=404)
        response = FileResponse(widget, media_type="text/html")
        response.headers["Cache-Control"] = "no-store"
        return response

    # ------------------------------------------------------------------ files
    @app.get("/files/{file_path:path}", include_in_schema=False)
    async def serve_file(file_path: str, download: bool = False) -> Response:
        # Only public artifact trees are downloadable; never the SQLite database or
        # any other private file that happens to live under DATA_DIR.
        normalized = file_path.replace("\\", "/")
        parts = PurePosixPath(normalized).parts
        if not parts or parts[0] not in {"assets", "projects", "exports"}:
            return JSONResponse({"detail": "file not found"}, status_code=404)
        if any(part in ("..", ".") for part in parts):
            return JSONResponse({"detail": "invalid file path"}, status_code=404)
        try:
            path = service.abs_path(normalized)
        except ServiceError:
            return JSONResponse({"detail": "invalid file path"}, status_code=404)
        allowed_root = (settings.resolved_data_dir / parts[0]).resolve()
        if not path.is_relative_to(allowed_root):
            return JSONResponse({"detail": "file not found"}, status_code=404)
        if not path.exists() or not path.is_file():
            return JSONResponse({"detail": "file not found"}, status_code=404)
        media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if path.suffix.lower() in {".pes", ".dst", ".jef", ".vp3", ".exp", ".zip"}:
            media_type = "application/octet-stream"
        headers = {}
        disposition = "attachment" if download else "inline"
        headers["Content-Disposition"] = f'{disposition}; filename="{path.name}"'
        if path.suffix.lower() in {".html", ".png", ".json"}:
            headers["Cache-Control"] = "no-cache"
        return FileResponse(path, media_type=media_type, headers=headers)

    # ---------------------------------------------------------------- options
    @app.get("/api/v1/presets", tags=["刺绣"])
    async def list_options() -> dict[str, Any]:
        return {"ok": True, **service.describe_options()}

    # ---------------------------------------------------------------- uploads
    @app.post("/api/v1/uploads", response_model=AssetResponse, tags=["刺绣"])
    async def upload_asset(
        request: Request,
        file: UploadFile = File(...),
        upload_token: str = Form(""),
    ) -> AssetResponse:
        token = upload_token or request.query_params.get("upload_token", "")
        if settings.auth_enabled():
            header = request.headers.get("authorization", "")
            supplied = header[7:].strip() if header.lower().startswith("bearer ") else ""
            bearer_ok = bool(supplied) and hmac.compare_digest(supplied, settings.api_auth_token)
            if not bearer_ok:
                service.verify_upload_token(token)
        elif token:
            # Verify eagerly even when auth is off so expired links fail loudly.
            service.verify_upload_token(token)

        limit = int(settings.max_upload_mb * 1024 * 1024)
        data = await file.read(limit + 1)
        if len(data) > limit:
            return JSONResponse(  # type: ignore[return-value]
                status_code=413,
                content={"detail": f"file exceeds {settings.max_upload_mb} MB"},
            )
        asset = await service.store_image_bytes(
            data,
            filename=file.filename or "upload.png",
            mime=file.content_type or "image/png",
            kind="upload",
        )
        return AssetResponse(
            asset_id=asset["id"],
            filename=asset["filename"],
            mime=asset["mime"],
            url=service.file_url(asset["rel_path"]),
            width=asset.get("width"),
            height=asset.get("height"),
            created_at=asset["created_at"],
        )

    @app.post("/api/v1/upload-sessions", response_model=UploadSessionResponse, tags=["刺绣"])
    async def create_upload_session(request: Request, body: UploadSessionRequest) -> UploadSessionResponse:
        payload = service.create_upload_session(
            note=body.note,
            base_url=_resolve_public_base(request, settings),
        )
        return UploadSessionResponse(**payload)

    # --------------------------------------------------------------- projects
    @app.post("/api/v1/projects", tags=["刺绣"])
    async def start_project(body: StartProjectRequest) -> dict[str, Any]:
        config = body.to_project_config()
        return {
            "ok": True,
            **(
                await service.start_project(
                    image_source=body.image_source,
                    config=config,
                    name=body.name,
                    note=body.note,
                )
            ),
        }

    @app.get("/api/v1/projects/{project_id}", tags=["刺绣"])
    async def project_summary(project_id: str) -> dict[str, Any]:
        return {"ok": True, **service.build_project_summary(project_id)}

    @app.get("/api/v1/projects/{project_id}/revisions", tags=["刺绣"])
    async def list_revisions(project_id: str) -> dict[str, Any]:
        return {"ok": True, **service.list_revisions(project_id)}

    @app.post("/api/v1/projects/{project_id}/revisions", tags=["刺绣"])
    async def revise_project(project_id: str, body: ReviseRequest) -> dict[str, Any]:
        return {
            "ok": True,
            **(
                await service.revise_project(
                    project_id=project_id,
                    base_revision_id=body.base_revision_id,
                    overrides=body.overrides(),
                    force_stage_from=body.force_stage_from,
                )
            ),
        }

    @app.get("/api/v1/projects/{project_id}/revisions/{revision_id}", tags=["刺绣"])
    async def revision_detail(project_id: str, revision_id: str) -> dict[str, Any]:
        return {"ok": True, **service.get_revision_detail(project_id, revision_id)}

    @app.get("/api/v1/jobs/{job_id}", tags=["刺绣"])
    async def job_status(job_id: str) -> dict[str, Any]:
        return {"ok": True, **service.get_job_status(job_id)}

    @app.post(
        "/api/v1/projects/{project_id}/export",
        response_model=ExportResponse,
        tags=["刺绣"],
    )
    async def export_bundle(project_id: str, body: ExportRequest) -> ExportResponse:
        payload = await asyncio.to_thread(
            service.export_bundle,
            project_id=project_id,
            revision_id=body.revision_id,
            formats=body.formats,
        )
        return ExportResponse(**payload)

    # -------------------------------------------------------------- MCP mount
    app.mount("/mcp", mcp_http_app)

    return app


def run() -> None:
    import argparse

    import uvicorn

    settings = get_settings()
    configure_logging(settings.log_level)
    try:
        require_image_provider(settings)
    except ProviderUnavailable as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    parser = argparse.ArgumentParser(description="Pet Photo to Embroidery HTTP server")
    parser.add_argument("--host", default=settings.host)
    parser.add_argument("--port", type=int, default=settings.port)
    parser.add_argument("--reload", action="store_true", help="reload on source changes (development)")
    args = parser.parse_args()
    uvicorn.run(
        "app.main:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        log_level=settings.log_level.lower(),
        reload=args.reload,
    )


if __name__ == "__main__":
    run()
