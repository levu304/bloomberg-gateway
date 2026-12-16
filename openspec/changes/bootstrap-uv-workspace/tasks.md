# Tasks

## 1. Workspace scaffolding

- [ ] 1.1 Create root `pyproject.toml` with only `[tool.uv.workspace] members = ["Bloomberg_API", "Handle_BB_API"]` and no `[project]` table; verify `uv version` is available and the file parses with `uv lock --help` run from the repo root.
- [ ] 1.2 Create `Bloomberg_API/pyproject.toml` with `name = "bloomberg-api"`, `requires-python = ">=3.9"`, `tool.uv.package = false`, and the exact pins from the old `requirements.txt` minus `blpapi`, plus `pytz` unpinned; verify the file parses by running `uv lock` from the repo root without a dependency error.
- [ ] 1.3 Create `Handle_BB_API/pyproject.toml` with `name = "handle-bb-api"`, `requires-python = ">=3.9"`, `tool.uv.package = false`, and `pandas` + `requests` unpinned; verify `uv lock` resolves both members from the workspace root.
- [ ] 1.4 Commit `uv.lock`; verify `uv lock --check` exits 0 at the repo root and that the lock names only `Bloomberg_API` and `Handle_BB_API` as members.
- [ ] 1.5 Run `uv sync --frozen` and verify the smoke import: `cd Bloomberg_API && uv run --frozen python -c "import flask, waitress, pandas, numpy, pytz, dotenv, aiohttp, requests, nest_asyncio"` exits 0.
- [ ] 1.6 Delete `Bloomberg_API/requirements.txt`; verify no build or doc reference remains with `git grep -n "requirements.txt"` returning only historical changelog or none, and `uv sync --frozen` still exits 0.
- [ ] 1.7 Add a short `README.md` section documenting `uv sync`, `cd Bloomberg_API && uv run python app.py`, and `uv add`; verify each command as written runs.

## 2. Container build

- [ ] 2.1 Resolve the `blpapi` pin: take the version currently installed in production, else the latest published at `https://blpapi.bloomberg.com/repository/releases/python/simple`, and set it as the `BLPAPI_VERSION` build ARG default; verify the version exists on that index page.
- [ ] 2.2 Rewrite `Bloomberg_API/Dockerfile` for uv: copy uv from `ghcr.io/astral-sh/uv`, set `UV_COMPILE_BYTECODE=1`, `UV_LINK_MODE=copy`, `UV_PYTHON_DOWNLOADS=0`, install `python3` and `python3-venv`, copy lock and member `pyproject.toml` files, run `uv sync --frozen --no-dev --no-install-project`, copy sources, set `WORKDIR /app/Bloomberg_API`, install pinned `blpapi` with `uv pip install --python /app/.venv/bin/python`, and set `CMD ["/app/.venv/bin/python3", "app.py"]`; verify with `docker build --progress=plain -f Bloomberg_API/Dockerfile -t blp_api:uv .` completing without pip installing any locked package.
- [ ] 2.3 Update `docker-compose.yaml` to `build: { context: ".", dockerfile: "Bloomberg_API/Dockerfile" }` and change nothing else; verify `docker compose config` shows context `.` plus the unchanged `5555:5000`, `ENV=production`, and `TZ`.
- [ ] 2.4 Extend the root `.dockerignore` with `openspec/`, `.agents/`, `.serena/`, `.opencode/`, and `.DS_Store`; verify with `docker run --rm blp_api:uv ls /app` that `openspec/` is absent and `/app/.venv` and `/app/Bloomberg_API` are present.
- [ ] 2.5 Confirm the stale-lock gate: make a throwaway dependency edit in a member `pyproject.toml`, verify the image build fails naming `uv.lock`, then revert the edit and verify the build succeeds again.

## 3. Integration verification

- [ ] 3.1 Start the service with `docker compose up -d` and verify `docker compose logs blp_api` contains the waitress startup line and `docker compose ps` shows the container running with port `5555->5000`; stop it afterwards.
- [ ] 3.2 Query a read-only route against `http://localhost:5555` and verify a JSON response; if no Bloomberg connection is available, record the exact connection error and confirm it matches the pre-change behavior instead of an import or dependency error.
- [ ] 3.3 Verify the change surface is dependency-only: `git diff --stat` names no file under `Bloomberg_API/` other than `Dockerfile`, `pyproject.toml`, and the deleted `requirements.txt`, and `Handle_BB_API/*.py` is untouched.
- [ ] 3.4 Record the supported developer interpreters (3.9-3.12) in `README.md` with the note that 3.13 needs `.python-version` plus a re-lock; verify the note matches the `requires-python` values in both member `pyproject.toml` files.

## Workflow follow-up

- Archive the change after review; `openspec/config.yaml` requires running `openspec sync` before archiving. This change sets `skip_specs: true`, so confirm the sync step is a no-op before proceeding.
