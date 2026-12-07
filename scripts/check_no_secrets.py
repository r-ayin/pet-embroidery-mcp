#!/usr/bin/env python3
"""Fail if a real API key, token or private key is present in the project.

Run locally before committing/pushing, and in GitHub Actions on every push.
The live .env is intentionally excluded: it must stay local and is gitignored.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXCLUDED_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", "data", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
EXCLUDED_FILES = {".env", ".env.example"}
TEXT_SUFFIXES = {".py", ".ts", ".js", ".json", ".yml", ".yaml", ".toml", ".md", ".txt", ".html", ".css", ".sh", ".env", ".example", ".cfg", ".ini"}

PATTERNS = [
    ("OpenAI-style key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b")),
    ("private key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("assigned provider secret", re.compile(r"(?:LK888_API_KEY|GEMINI_API_KEY|OPENAI_API_KEY|FAL_KEY|API_AUTH_TOKEN|UPLOAD_TOKEN_SECRET)\s*=\s*[\"']?(?!\s*$|your[_-]|placeholder|changeme|<)[A-Za-z0-9_\-]{16,}", re.I)),
]


def candidate_files() -> list[Path]:
    try:
        tracked = subprocess.run(
            ["git", "-C", str(ROOT), "ls-files"],
            capture_output=True, text=True, check=True,
        ).stdout.splitlines()
        return [ROOT / item for item in tracked if item]
    except Exception:
        result = []
        for path in ROOT.rglob("*"):
            if not path.is_file() or any(part in EXCLUDED_DIRS for part in path.parts):
                continue
            if path.name in EXCLUDED_FILES:
                continue
            result.append(path)
        return result


def main() -> int:
    findings = []
    for path in candidate_files():
        try:
            relative = path.relative_to(ROOT)
        except ValueError:
            continue
        if path.name in EXCLUDED_FILES or any(part in EXCLUDED_DIRS for part in relative.parts):
            continue
        if path.suffix.lower() not in TEXT_SUFFIXES and path.name not in {"Dockerfile", ".gitignore", ".dockerignore"}:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for label, pattern in PATTERNS:
            for match in pattern.finditer(text):
                matched = match.group(0).lower()
                if label == "assigned provider secret" and any(
                    marker in matched
                    for marker in ("replace-with", "super-secret-token", "test-token", "changeme", "placeholder", "your-", "dummy", "fake")
                ):
                    continue
                line = text.count("\n", 0, match.start()) + 1
                findings.append(f"{relative}:{line}: {label}")
    if findings:
        print("Secret scan FAILED. Remove the secret and rotate it before pushing:")
        for finding in findings:
            print(" -", finding)
        return 1
    print("Secret scan passed: no API keys/tokens/private keys found in project files.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
