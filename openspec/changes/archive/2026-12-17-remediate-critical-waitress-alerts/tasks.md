# Tasks

## 1. Dependency upgrade

- [x] 1.1 Resolve the latest available Waitress 3.x release from PyPI; confirm it is at or above `3.0.1` (first patched version for GHSA-9298-4cf8-g4wj and GHSA-3f84-rpwh-47g6)
- [x] 1.2 Set `waitress==<resolved 3.x>` in `Bloomberg_API/pyproject.toml` (line 12), replacing `waitress==2.1.2`; change no other pin
- [x] 1.3 Regenerate the workspace lockfile from the repository root (`uv lock`), then inspect the `uv.lock` diff: only the Waitress package entry and the `bloomberg-api` metadata specifier should change — stop and investigate if anything else moved
- [x] 1.4 Run `uv sync --locked` at the workspace root and confirm it succeeds on the current Python

## 2. Verification

- [x] 2.1 Run the quality gate locally: `uv run ruff check Bloomberg_API Handle_BB_API tests`, `uv run ruff format --check Bloomberg_API Handle_BB_API tests`, `uv run mypy Bloomberg_API Handle_BB_API tests`, `uv run pytest --cov` — all pass (CI additionally runs the matrix on Python 3.10 and 3.11)
- [x] 2.2 Docker smoke test: build `Bloomberg_API/Dockerfile` and start the container with `ENV=production`; confirm the Waitress `serve()` process starts and stays up on port 5000
- [x] 2.3 Re-query open Dependabot alerts (`severity=critical`, plus `severity=high` filtered to `waitress`): zero open Waitress alerts remain, and no other package's alert count changed

## 3. Close-out

- [x] 3.1 Confirm `git diff` touches only `Bloomberg_API/pyproject.toml` and `uv.lock`; if the latest 3.x failed the gate and the fallback `3.0.1` pin was used instead, record that in the pull request description
