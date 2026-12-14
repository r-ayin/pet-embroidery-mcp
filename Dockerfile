# syntax=docker/dockerfile:1.7

# ---- Rust stage: builds the Hybrid PES core ---------------------------------
FROM rust:1-slim AS rust-build
WORKDIR /src
COPY rust/Cargo.toml rust/Cargo.lock rust/rust-toolchain.toml ./
COPY rust/crates ./crates
RUN cargo build --release --locked --bin pet-embroidery

# ---- Python runtime ---------------------------------------------------------
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# opencv-python-headless needs libglib; the rest keeps the image small.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libglib2.0-0 ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
COPY app ./app
COPY static ./static
COPY tools/pes-objects ./tools/pes-objects

RUN pip install --upgrade pip \
    && pip install .

# Hybrid PES binary from the Rust stage.
COPY --from=rust-build /src/target/release/pet-embroidery /usr/local/bin/pet-embroidery
RUN chmod 0755 /usr/local/bin/pet-embroidery

RUN useradd --create-home --shell /bin/bash appuser \
    && mkdir -p /data/assets /data/projects /data/exports \
    && chown -R appuser:appuser /app /data

USER appuser

ENV DATA_DIR=/data \
    HOST=0.0.0.0 \
    PORT=8000 \
    PUBLIC_BASE_URL=http://127.0.0.1:8000 \
    ALLOW_LOCAL_PATHS=false \
    PET_EMBROIDERY_BIN=/usr/local/bin/pet-embroidery

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"

CMD ["python", "-m", "app.mcp_server"]
