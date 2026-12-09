"""SQLite persistence for assets, projects, revisions, jobs and exports.

The schema is intentionally boring: one small local file, WAL mode, JSON columns
for flexible payloads. Every method is synchronous and cheap; async callers use
it directly inside the event loop or wrap it in asyncio.to_thread for bulk work.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS assets (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL DEFAULT 'upload',
    filename TEXT NOT NULL,
    mime TEXT NOT NULL DEFAULT 'image/png',
    rel_path TEXT NOT NULL,
    sha256 TEXT,
    width INTEGER,
    height INTEGER,
    created_at TEXT NOT NULL,
    meta_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    base_asset_id TEXT,
    latest_revision_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    meta_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS revisions (
    id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    parent_revision_id TEXT,
    status TEXT NOT NULL DEFAULT 'queued',
    config_json TEXT NOT NULL,
    stages_planned_json TEXT NOT NULL DEFAULT '[]',
    stages_executed_json TEXT NOT NULL DEFAULT '[]',
    reused_stages_json TEXT NOT NULL DEFAULT '[]',
    reused_from_revision_id TEXT,
    stage1_art_path TEXT,
    stage2_clean_path TEXT,
    stitch_path TEXT,
    stitch_paths_json TEXT NOT NULL DEFAULT '{}',
    preview_path TEXT,
    worksheet_path TEXT,
    worksheet_json_path TEXT,
    thread_palette_json TEXT NOT NULL DEFAULT '[]',
    linter_json TEXT,
    stitch_stats_json TEXT,
    error TEXT,
    created_at TEXT NOT NULL,
    completed_at TEXT,
    PRIMARY KEY (project_id, id)
);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    revision_id TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'create',
    status TEXT NOT NULL DEFAULT 'queued',
    stage TEXT NOT NULL DEFAULT '',
    progress INTEGER NOT NULL DEFAULT 0,
    message TEXT NOT NULL DEFAULT '',
    error TEXT,
    payload_json TEXT NOT NULL DEFAULT '{}',
    result_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_revisions_project ON revisions(project_id, seq);
CREATE INDEX IF NOT EXISTS idx_jobs_project ON jobs(project_id, created_at);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
"""

REVISION_JSON_FIELDS = {
    "config_json": "config",
    "stages_planned_json": "stages_planned",
    "stages_executed_json": "stages_executed",
    "reused_stages_json": "reused_stages",
    "stitch_paths_json": "stitch_paths",
    "thread_palette_json": "thread_palette",
    "linter_json": "linter",
    "stitch_stats_json": "stitch_stats",
}
REVISION_UPDATE_FIELDS = {
    "status",
    "config_json",
    "stages_planned_json",
    "stages_executed_json",
    "reused_stages_json",
    "reused_from_revision_id",
    "stage1_art_path",
    "stage2_clean_path",
    "stitch_path",
    "stitch_paths_json",
    "preview_path",
    "worksheet_path",
    "worksheet_json_path",
    "thread_palette_json",
    "linter_json",
    "stitch_stats_json",
    "error",
    "completed_at",
}
JOB_UPDATE_FIELDS = {"status", "stage", "progress", "message", "error", "result_json"}


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _json(value: Any, default: Any = None) -> str:
    if value is None:
        value = default if default is not None else {}
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _loads(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ core
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(SCHEMA)

    # ----------------------------------------------------------------- assets
    def add_asset(
        self,
        *,
        filename: str,
        mime: str,
        rel_path: str,
        sha256: str = "",
        width: int | None = None,
        height: int | None = None,
        kind: str = "upload",
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        asset_id = uuid.uuid4().hex
        now = utcnow()
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO assets (id, kind, filename, mime, rel_path, sha256, width, height, created_at, meta_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (asset_id, kind, filename, mime, rel_path, sha256, width, height, now, _json(meta or {})),
            )
        return self.get_asset(asset_id)  # type: ignore[return-value]

    def get_asset(self, asset_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM assets WHERE id=?", (asset_id,)).fetchone()
        if not row:
            return None
        data = dict(row)
        data["meta"] = _loads(data.pop("meta_json", "{}"), {})
        return data

    # --------------------------------------------------------------- projects
    def create_project(
        self,
        *,
        name: str,
        base_asset_id: str | None,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        project_id = uuid.uuid4().hex[:12]
        now = utcnow()
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO projects (id, name, base_asset_id, latest_revision_id, created_at, updated_at, meta_json)
                   VALUES (?,?,?,NULL,?,?,?)""",
                (project_id, name or "Untitled pet embroidery", base_asset_id, now, now, _json(meta or {})),
            )
        return self.get_project(project_id)  # type: ignore[return-value]

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
        if not row:
            return None
        data = dict(row)
        data["meta"] = _loads(data.pop("meta_json", "{}"), {})
        return data

    def update_project_latest(self, project_id: str, revision_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE projects SET latest_revision_id=?, updated_at=? WHERE id=?",
                (revision_id, utcnow(), project_id),
            )

    # -------------------------------------------------------------- revisions
    def next_revision_seq(self, project_id: str) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) + 1 AS next FROM revisions WHERE project_id=?",
                (project_id,),
            ).fetchone()
        return int(row["next"]) if row else 1

    def create_revision(
        self,
        *,
        project_id: str,
        config: dict[str, Any],
        parent_revision_id: str | None = None,
        stages_planned: Iterable[str] | None = None,
        status: str = "queued",
    ) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            seq = int(
                conn.execute(
                    "SELECT COALESCE(MAX(seq), 0) + 1 FROM revisions WHERE project_id=?",
                    (project_id,),
                ).fetchone()[0]
            )
            revision_id = f"rev_{seq}"
            now = utcnow()
            conn.execute(
                """INSERT INTO revisions
                   (id, project_id, seq, parent_revision_id, status, config_json, stages_planned_json, created_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (
                    revision_id,
                    project_id,
                    seq,
                    parent_revision_id,
                    status,
                    _json(config),
                    _json(list(stages_planned or [])),
                    now,
                ),
            )
        return self.get_revision(project_id, revision_id)  # type: ignore[return-value]

    def get_revision(self, project_id: str, revision_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM revisions WHERE project_id=? AND id=?",
                (project_id, revision_id),
            ).fetchone()
        return self._decode_revision(row) if row else None

    def resolve_revision_id(self, project_id: str, revision_id: str = "latest") -> str | None:
        if revision_id and revision_id != "latest":
            return revision_id if self.get_revision(project_id, revision_id) else None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id FROM revisions WHERE project_id=? ORDER BY seq DESC LIMIT 1",
                (project_id,),
            ).fetchone()
        return row["id"] if row else None

    def list_revisions(self, project_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM revisions WHERE project_id=? ORDER BY seq ASC",
                (project_id,),
            ).fetchall()
        return [self._decode_revision(row) for row in rows]

    def update_revision(self, project_id: str, revision_id: str, **fields: Any) -> None:
        cleaned = {k: v for k, v in fields.items() if k in REVISION_UPDATE_FIELDS}
        if not cleaned:
            return
        assignments = ", ".join(f"{key}=?" for key in cleaned)
        values = [cleaned[key] for key in cleaned] + [project_id, revision_id]
        with self._lock, self._connect() as conn:
            conn.execute(
                f"UPDATE revisions SET {assignments} WHERE project_id=? AND id=?",
                values,
            )

    def complete_revision(self, project_id: str, revision_id: str, **fields: Any) -> None:
        fields.setdefault("status", "completed")
        fields.setdefault("completed_at", utcnow())
        fields.setdefault("error", None)
        self.update_revision(project_id, revision_id, **fields)

    def fail_revision(self, project_id: str, revision_id: str, error: str) -> None:
        self.update_revision(
            project_id,
            revision_id,
            status="failed",
            error=error[:4000],
            completed_at=utcnow(),
        )

    def _decode_revision(self, row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        for column, key in REVISION_JSON_FIELDS.items():
            default: Any = [] if column.endswith("_json") and key != "stitch_paths" else {}
            if key in ("linter", "stitch_stats"):
                default = None
            data[key] = _loads(data.pop(column, None), default)
        return data

    # ------------------------------------------------------------------- jobs
    def create_job(
        self,
        *,
        project_id: str,
        revision_id: str,
        kind: str = "create",
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        job_id = uuid.uuid4().hex
        now = utcnow()
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO jobs (id, project_id, revision_id, kind, status, stage, progress, message,
                                     payload_json, created_at, updated_at)
                   VALUES (?,?,?,?, 'queued', 'queued', 0, '', ?, ?, ?)""",
                (job_id, project_id, revision_id, kind, _json(payload or {}), now, now),
            )
        return self.get_job(job_id)  # type: ignore[return-value]

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            return None
        data = dict(row)
        data["payload"] = _loads(data.pop("payload_json", "{}"), {})
        data["result"] = _loads(data.pop("result_json", None), None)
        return data

    def update_job(self, job_id: str, **fields: Any) -> None:
        cleaned = {k: v for k, v in fields.items() if k in JOB_UPDATE_FIELDS}
        if not cleaned:
            return
        assignments = ", ".join(f"{key}=?" for key in cleaned)
        values = [cleaned[key] for key in cleaned] + [utcnow(), job_id]
        with self._lock, self._connect() as conn:
            conn.execute(
                f"UPDATE jobs SET {assignments}, updated_at=? WHERE id=?",
                values,
            )

    def list_jobs_by_status(self, statuses: Iterable[str]) -> list[dict[str, Any]]:
        wanted = tuple(statuses)
        if not wanted:
            return []
        placeholders = ",".join("?" for _ in wanted)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT id FROM jobs WHERE status IN ({placeholders}) ORDER BY created_at ASC",
                wanted,
            ).fetchall()
        jobs: list[dict[str, Any]] = []
        for row in rows:
            job = self.get_job(row["id"])
            if job:
                jobs.append(job)
        return jobs

    def list_jobs_for_project(self, project_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id FROM jobs WHERE project_id=? ORDER BY created_at ASC",
                (project_id,),
            ).fetchall()
        jobs: list[dict[str, Any]] = []
        for row in rows:
            job = self.get_job(row["id"])
            if job:
                jobs.append(job)
        return jobs
