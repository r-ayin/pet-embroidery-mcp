"""Application configuration loaded from environment / .env via Pydantic Settings."""

from __future__ import annotations

import logging
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

log = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent
DEV_UPLOAD_SECRET = "pet-embroidery-local-dev-secret-change-me"


def _default_data_dir() -> Path:
    """Prefer the checkout's data/; fall back to the current directory for installed runs."""

    if (BASE_DIR / "pyproject.toml").exists():
        return BASE_DIR / "data"
    return (Path.cwd() / "data").resolve()


def _default_static_dir() -> Path:
    """Find the widget directory in source, Docker (/app) and editable installs."""

    candidates = [BASE_DIR / "static", Path.cwd() / "static", Path(__file__).resolve().parent / "static"]
    for candidate in candidates:
        if (candidate / "widget").is_dir():
            return candidate
    return BASE_DIR / "static"


class Settings(BaseSettings):
    """All runtime configuration. Every field can be overridden through the environment."""

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # -- application -------------------------------------------------------
    app_name: str = "Pet Photo to Embroidery MCP"
    environment: str = "development"
    host: str = "0.0.0.0"
    port: int = 8000
    log_level: str = "INFO"
    data_dir: Path = Field(default_factory=_default_data_dir)
    static_dir: Path = Field(default_factory=_default_static_dir)

    # -- security ----------------------------------------------------------
    api_auth_token: str = ""
    protect_files: bool = False
    upload_token_secret: str = ""
    upload_token_ttl_s: int = 3600
    max_upload_mb: float = 25.0
    allow_local_paths: bool = True
    cors_origins: str = "*"
    rate_limit_generate_per_min: int = 12
    rate_limit_api_per_min: int = 120

    # -- jobs / pipeline ---------------------------------------------------
    job_workers: int = 2
    working_size: int = 1024
    public_base_url: str = "http://127.0.0.1:8000"

    # -- digitizer ---------------------------------------------------------
    zigzag_bin: str = "zigzag"
    zigzag_cmd_template: str = ""
    zigzag_timeout_s: int = 180
    allow_fallback_digitizer: bool = True
    pet_embroidery_bin: str = ""
    pes_objects: bool = True
    v9_mode: str = "regions"
    v9_template: str = ""
    v9_fill_template: str = ""

    # -- providers ---------------------------------------------------------
    default_provider: str = "auto"
    gemini_api_key: str = ""
    gemini_image_model: str = "gemini-3.1-flash-image"
    openai_api_key: str = ""
    openai_image_model: str = "gpt-image-2.5-flare"
    fal_key: str = ""
    fal_model: str = "fal-ai/flux-pro/kontext"
    lk888_api_key: str = ""
    lk888_base_url: str = "https://api.lk888.ai"
    lk888_image_model: str = "tt-image-2.6"
    lk888_timeout_s: int = 240

    # -- derived helpers ---------------------------------------------------
    @property
    def _project_base(self) -> Path:
        if (BASE_DIR / "pyproject.toml").exists():
            return BASE_DIR
        return Path.cwd()

    @property
    def resolved_data_dir(self) -> Path:
        path = self.data_dir
        if not path.is_absolute():
            path = (self._project_base / path).resolve()
        return path

    @property
    def db_path(self) -> Path:
        return self.resolved_data_dir / "embroidery.sqlite3"

    @property
    def assets_dir(self) -> Path:
        return self.resolved_data_dir / "assets"

    @property
    def projects_dir(self) -> Path:
        return self.resolved_data_dir / "projects"

    @property
    def exports_dir(self) -> Path:
        return self.resolved_data_dir / "exports"

    @property
    def resolved_static_dir(self) -> Path:
        path = self.static_dir
        if not path.is_absolute():
            path = (self._project_base / path).resolve()
        return path

    @property
    def upload_secret(self) -> str:
        if self.upload_token_secret:
            return self.upload_token_secret
        if self.api_auth_token:
            return self.api_auth_token
        return DEV_UPLOAD_SECRET

    @property
    def cors_origin_list(self) -> list[str]:
        raw = (self.cors_origins or "*").strip()
        if raw == "*":
            return ["*"]
        return [item.strip() for item in raw.split(",") if item.strip()]

    @property
    def base_url(self) -> str:
        return (self.public_base_url or "http://127.0.0.1:8000").rstrip("/")

    def ensure_directories(self) -> None:
        for path in (
            self.resolved_data_dir,
            self.assets_dir,
            self.projects_dir,
            self.exports_dir,
            self.resolved_static_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)

    def auth_enabled(self) -> bool:
        return bool(self.api_auth_token.strip())


_settings_cache: Settings | None = None


def get_settings(refresh: bool = False) -> Settings:
    """Return the process-wide settings singleton (tests usually build Settings directly)."""

    global _settings_cache
    if _settings_cache is None or refresh:
        _settings_cache = Settings()
    return _settings_cache


def set_settings(settings: Settings) -> Settings:
    global _settings_cache
    _settings_cache = settings
    return settings


def configure_logging(level: str | None = None) -> None:
    logging.basicConfig(
        level=getattr(logging, (level or get_settings().log_level or "INFO").upper(), logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s | %(message)s",
    )
