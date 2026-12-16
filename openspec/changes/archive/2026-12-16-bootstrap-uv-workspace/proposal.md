# Proposal

## Why

The repository has no reproducible dependency source. `Bloomberg_API` is installed from a hand-maintained `requirements.txt` that has already drifted from the code (`pytz` is imported but never listed), `blpapi` is installed as an unpinned extra step, and the `Handle_BB_API` scripts have no dependency declaration at all. Every `pip install` resolves to whatever is current, so two builds of the same commit can differ.

## What Changes

- Add a root `pyproject.toml` declaring a uv workspace with `Bloomberg_API` and `Handle_BB_API` as members.
- Add a member `pyproject.toml` per workspace member. `Handle_BB_API` is declared `tool.uv.package = false` because its modules are flat scripts, not an installable package.
- Declare `requires-python >= 3.9` and commit a single universal `uv.lock` covering both members.
- Migrate the concrete dependency set from `requirements.txt` into `Bloomberg_API/pyproject.toml`, preserving exact versions; add the missing `pytz`.
- **BREAKING (build only)**: rebuild the Docker image with uv instead of pip. `uv sync --frozen --no-dev` installs from the lock; the image fails to build if the lock is out of date.
- Keep `blpapi` out of the lock. The Dockerfile installs a pinned `blpapi` from Bloomberg's package index into the uv-managed environment via `uv pip install`.
- Move the `docker-compose.yaml` build context from `Bloomberg_API/` to the repository root so the image can read `uv.lock`; the Dockerfile path and every runtime setting stay the same.
- Delete `Bloomberg_API/requirements.txt`. `uv.lock` becomes the single dependency source.
- Leave application code, HTTP routes, and `docker-compose.yaml` runtime settings unchanged.

## Capabilities

None. This is a tooling and dependency-management change: no spec-level behavior changes, so the change sets `skip_specs: true` instead of inventing requirements.

### New Capabilities

None.

### Modified Capabilities

None.

## Impact

- New files: `pyproject.toml` (workspace root), `Bloomberg_API/pyproject.toml`, `Handle_BB_API/pyproject.toml`, `uv.lock`.
- Removed files: `Bloomberg_API/requirements.txt`.
- Modified: `Bloomberg_API/Dockerfile`.
- Review: `docker-compose.yaml` build context and port mapping, `.dockerignore` and `.gitignore` for `.venv/` and `uv.lock` handling.
- Developer workflow becomes `uv sync` and `uv run`; the deployed image still runs the same Flask app on the same port.
- No functional change to the Bloomberg API surface.
