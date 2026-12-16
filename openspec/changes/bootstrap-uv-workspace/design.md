# Design

## Context

See `proposal.md` - Why for motivation. Current state that shapes the approach:

- `Bloomberg_API` is a Flask app with 19 routes, launched from `app.py`: `app.run` on port 5555 in development, `waitress.serve` on port 5000 otherwise. Compose publishes `5555:5000` and sets `ENV=production`.
- Modules import each other flat (`from blp1 import ApiBB`), so the directory, not a package, is the unit Python needs on `sys.path`.
- `app.py` and `blp1.py` both call `dotenv_values(".env.development")`, resolved against the process working directory. The runtime working directory is therefore part of current behavior.
- The base image is `debian:11-slim`, whose system Python is 3.9. `requirements.txt` pins versions chosen for that interpreter.
- `blpapi` exists only on Bloomberg's package index. It also needs a licensed terminal/API connection at runtime.
- Compose builds with context `Bloomberg_API/`. A workspace lock lives at the repository root, which is outside that context.
- `.dockerignore` already exists at the repo root and excludes `.venv/`, `__pycache__/`, `.git/`, and `.env*`.

Build and dependency topology after the change (container/deployment level, lightweight):

```
  Build host / Docker build (context = repo root)
  +---------------------------------------------------------------+
  |  pyproject.toml (workspace)     uv.lock (universal)            |
  |            |                        |                          |
  |            +----------+-------------+                          |
  |                       v                                        |
  |                 uv sync --frozen --no-dev                      |
  |                       |                                        |
  |                       v                                        |
  |           /app/.venv  (flask, waitress, pandas, numpy,         |
  |                       aiohttp, requests, pytz, dotenv, ...)    |
  |                       ^                                        |
  |   Bloomberg index ----+  uv pip install --python               |
  |   blpapi==<pinned>       /app/.venv/bin/python blpapi          |
  +---------------------------------------------------------------+
                       |
                       v
  +---------------------------------------------------------------+
  |  Image: debian:12-slim + uv binary, system Python 3.11         |
  |    /app/Bloomberg_API/  (app.py, blp1.py, ... + .env.*)        |
  |    WORKDIR /app/Bloomberg_API                                  |
  |    CMD /app/.venv/bin/python3 app.py                           |
  +---------------------------------------------------------------+
                       |
                       v
             compose: blp_api, 5555 -> 5000
```

Workspace layout:

```
  pyproject.toml          virtual root: [tool.uv.workspace] members only
  uv.lock                 one lock for both members
  .venv/                  one environment for the repo (gitignored)
  Bloomberg_API/
    pyproject.toml        tool.uv.package = false, service deps
    Dockerfile            uv-based build (context is repo root)
  Handle_BB_API/
    pyproject.toml        tool.uv.package = false, pandas + requests
```

Diagram notes: the root is a virtual workspace, not a package; members are virtual too, so `uv sync` installs only third-party dependencies and no local build step runs. The `.venv` sits at the workspace root, inside the image. `blpapi` enters that environment through `uv pip`, not the lock. The runtime working directory stays the directory that holds `.env.development`.

## Goals / Non-Goals

**Goals:**

- One committed lock covering every import of both directories, including the currently unlistable `pytz`.
- The production image installs dependencies from that lock only, and fails fast when the lock is stale.
- A single uv command at the repo root gives a working environment for the service and for the client scripts.
- Zero changes to application modules, routes, ports, or environment variables.

**Non-Goals:**

- Turning the directories into installable packages (`__init__.py`, entry points, import rewrites).
- Removing the observed-unused `asgiref`, or otherwise auditing the dependency set.
- Upgrading Flask, pandas, numpy, or fixing the Flask 2.2 / Werkzeug pin beyond what resolution requires. The base image moves from `debian:11-slim` (Python 3.9) to `debian:12-slim` (Python 3.11) because bullseye left LTS support; no application code changes with it.
- Adding tests, CI, or a lint/typecheck toolchain. The only checks are lock and image verification.
- Generating a `requirements.txt` export.

## Decisions

### D1: Virtual workspace root, both directories as members

Root `pyproject.toml` holds only `[tool.uv.workspace] members = ["Bloomberg_API", "Handle_BB_API"]`. It has no `[project]` table; uv supports a virtual root and locks the whole workspace from it. Each member declares its own `requires-python`; uv enforces the intersection across the workspace.

Alternatives: a single umbrella root project holding all dependencies (no per-directory boundary, blurs which script needs what), separate uv projects with separate locks (duplicate environments, no shared resolution), leaving `Handle_BB_API` on pip (keeps the second dependency world that motivated the change).

### D2: Members set `tool.uv.package = false`

Neither directory is a Python package: modules import each other flat and are executed as scripts. With `package = false`, uv treats each member as virtual and installs only its dependencies. This avoids adding packaging metadata, moving files, or rewriting imports.

Alternative: convert `Bloomberg_API` into a proper package to gain entry points and testability. Rejected as unrelated scope; it would touch every module and the Dockerfile command.

### D3: Version-agnostic workspace, `requires-python >= 3.9`

Both members declare `requires-python = ">=3.9"`. No `.python-version` file is committed. The lock is universal, resolved across platforms and interpreters. The image runs Debian 12's system Python 3.11 (bullseye reached end of LTS support in August 2026), and `UV_PYTHON_DOWNLOADS=0` prevents uv from fetching another interpreter.

Alternatives: pin 3.9 everywhere (rejected by request), move the runtime to a uv-managed 3.12+ (requires retesting every pin and confirming `blpapi` cp312 wheels).

Accepted cost: developers on Python 3.13 may be unable to sync, because pinned `pandas==1.5.3` would need an sdist build. Documented as a risk with a one-line reversal (add `.python-version`, re-lock).

### D4: Preserve exact pins from `requirements.txt`, add `pytz`

`flask==2.2.2`, `Werkzeug==2.2.2`, `pandas==1.5.3`, `numpy==1.26.4`, `nest-asyncio==1.5.6`, `python-dotenv==1.0.0`, `waitress==2.1.2`, `asgiref==3.7.2`, `requests==2.31.0`, `aiohttp==3.8.4` move verbatim into `Bloomberg_API/pyproject.toml`. `pytz` is added without a pin; `uv.lock` records the resolved version. `Handle_BB_API` declares `pandas` and `requests` without pins, so the workspace intersection matches the service's pins.

Alternative: relax everything to ranges (`flask>=2.2,<3`). Rejected: it silently changes what production installs, which this change is meant to eliminate.

### D5: `blpapi` stays outside the lock, pinned in the Dockerfile

The Dockerfile installs it after `uv sync`:

```
ARG BLPAPI_VERSION=<pin>
RUN uv pip install --python /app/.venv/bin/python \
    --index-url https://blpapi.bloomberg.com/repository/releases/python/simple \
    "blpapi==${BLPAPI_VERSION}"
```

Rationale: `uv lock` would otherwise need Bloomberg index access on every machine and CI run, and local syncs would fail off-terminal. The pin lives in one place (`ARG`) and is visible in the image metadata.

Alternatives: declare it in `[project.dependencies]` with a `[[tool.uv.index]]` (full lock coverage, but every `uv sync` needs Bloomberg's repository reachable), or an optional extra (same network requirement, deferred).

### D6: Single-stage Dockerfile driven by `uv sync --locked`

Replace the pip steps with the uv binary copied from `ghcr.io/astral-sh/uv`, `UV_COMPILE_BYTECODE=1`, `UV_LINK_MODE=copy`, `UV_PYTHON_DOWNLOADS=0`. Layer order: copy `pyproject.toml`, member `pyproject.toml` files, and `uv.lock`; run `uv sync --locked --no-dev --no-install-project` (`--locked` rather than `--frozen`: it verifies `uv.lock` is current and fails fast, which is the stated goal); then copy the sources. Keep `apt-get install python3 python3-venv` so the system interpreter exists.

The existing Dockerfile declares a build stage but has no second `FROM`; it is single-stage in practice. Adding a real multi-stage split would only shrink an image that still has to carry source and the virtualenv. `--no-install-project` is retained for cache stability and is a no-op for virtual members.

Alternative: keep pip for `blpapi` and uv for the rest (two installers, unclear ownership), or a real multi-stage build (no size win here).

### D7: Compose build context moves to the repository root

`docker-compose.yaml` changes to `build: { context: ".", dockerfile: "Bloomberg_API/Dockerfile" }` plus a service-level `platform: "linux/amd64"` (the `version: "3.7"` schema rejected `build.platform`). The platform is pinned because `blpapi` publishes no Linux arm64 wheel, so a build on an Apple Silicon host otherwise fails at the `blpapi` step. Everything else in the service definition stays: container name, `TZ`, `ENV=production`, `5555:5000`, `extra_hosts`, network.

Root `.dockerignore` gains `openspec/`, `.agents/`, `.serena/`, `.opencode/` so the wider context stays small. Existing entries already cover `.env*`, `.venv/`, caches, and `.DS_Store`. Do not add a blanket `*.lock` rule: it would exclude `uv.lock` and break `uv sync --locked`.

Alternative: keep context `Bloomberg_API/` and copy a second lock into the directory. Rejected: two locks, guaranteed drift.

### D8: Delete `Bloomberg_API/requirements.txt`

`uv.lock` is the only dependency source. `uv export` reproduces a requirements file on demand.

### D9: Runtime command and working directory

Image `WORKDIR` is `/app/Bloomberg_API`, and the command is `/app/.venv/bin/python3 app.py`. The virtualenv lives at the workspace root (`/app/.venv`) because uv places one environment per workspace. Flat imports work because the script's own directory is first on `sys.path`; `dotenv_values(".env.development")` keeps resolving against the same relative files as today.

Alternative: `uv run --no-sync python app.py` as the command (works, but puts uv in the container's runtime path for no benefit).

## Risks / Trade-offs

- **Pinned legacy deps + universal lock**: `pandas==1.5.3` and `aiohttp==3.8.4` have no wheels for Python 3.12+, so a developer using 3.12 or newer gets an sdist build failure. Mitigation: supported interpreters 3.9-3.11 are documented in `README.md`; if it blocks, add `.python-version` and re-lock, which reverses only D3.
- **Python moved 3.9 to 3.11 with the base image**: the pins were chosen for Debian 11's 3.9 and now install on Debian 12's 3.11. Mitigation: the image builds, and `flask`, `pandas`, `numpy`, `waitress`, `pytz`, `aiohttp`, and `blpapi` all import in the built image (3.11.2); run migration step 4 (one read-only route returns 200) before release.
- **`blpapi` outside the lock**: it is the one dependency `uv sync` cannot verify. Mitigation: single `BLPAPI_VERSION` ARG at the top of the Dockerfile; image builds fail loudly when the version is unpublished.
- **Stale-lock builds**: `--locked` fails instead of re-resolving. Mitigation: intentional; the error message names `uv.lock`, and `uv lock` is the fix.
- **Wider build context**: root context now includes docs and tooling directories. Mitigation: `.dockerignore` additions in D7; verify with `docker build --progress=plain` that no unexpected paths are copied.
- **`uv sync` needs a writable venv path in the image**: creating `.venv` as root inside `/app` is fine for this image; if a non-root user is added later, the venv must be created before dropping privileges.
- **Unused `asgiref`**: carried over untouched to keep the change surgical. It may be removed in a later change with its own verification.
- **`blpapi` version unknown**: the repository never pinned it. Migration takes the version currently installed in production, or the latest published release, and records it as the ARG default.

## Migration Plan

1. Land the workspace files, member `pyproject.toml` files, and `uv.lock`; delete `requirements.txt`.
2. Verify locally: `uv sync --locked` succeeds, then `uv run --directory Bloomberg_API python -c "import flask, pandas, numpy, waitress"`.
3. Rewrite the Dockerfile and compose build context; rebuild with `docker compose build`.
4. Smoke: `docker compose up -d`, then request one read-only route and confirm HTTP 200 and JSON shape.
5. Rollback: revert the commit; the previous Dockerfile and `requirements.txt` come back from git, and the image rebuilds without uv.
