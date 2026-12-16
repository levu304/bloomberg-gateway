FROM debian:12-slim AS build

COPY --from=ghcr.io/astral-sh/uv:0.12.10 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0

RUN apt-get update && \
    apt-get install --no-install-suggests --no-install-recommends --yes python3 python3-venv && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml uv.lock ./
COPY Bloomberg_API/pyproject.toml ./Bloomberg_API/pyproject.toml
COPY Handle_BB_API/pyproject.toml ./Handle_BB_API/pyproject.toml
RUN uv sync --locked --no-dev --no-install-project

COPY Bloomberg_API ./Bloomberg_API

ARG BLPAPI_VERSION=3.26.11.1
RUN uv pip install --python /app/.venv/bin/python \
    --index-url https://blpapi.bloomberg.com/repository/releases/python/simple \
    "blpapi==${BLPAPI_VERSION}"

WORKDIR /app/Bloomberg_API
CMD ["/app/.venv/bin/python3", "app.py"]
