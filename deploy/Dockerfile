# LeadBeast app + worker image.
# Multi-arch build: works on x86_64 and ARM (Oracle Cloud Ampere A1).

FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy

# WeasyPrint + Playwright runtime deps
# libatomic1 is required by Playwright's bundled node binary on
# bookworm-slim (missing from the slim base image).
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz0b libffi8 \
    fonts-inter fonts-firacode \
    libatomic1 \
    curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml uv.lock* README.md /app/
COPY src /app/src

RUN uv sync --frozen --no-dev --no-install-project
RUN uv sync --frozen --no-dev

# Playwright needs the actual browser binary + its native deps. The website
# discovery detector + the Yelp/LinkedIn/Facebook research tasks all launch
# headless Chromium from the worker container.
RUN uv run playwright install --with-deps chromium

COPY alembic /app/alembic
COPY alembic.ini /app/
COPY packs /app/packs

EXPOSE 8000

CMD ["uv", "run", "uvicorn", "leadbeast.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
