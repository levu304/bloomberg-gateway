# Tasks

## 1. Dependency upgrade

- [x] 1.1 Resolve the latest available aiohttp 3.14.x, Flask 3.1.x, and Werkzeug 3.1.x releases from PyPI; verify each release's `requires_python` admits both Python 3.10 and 3.11, that aiohttp is at or above 3.14.4, and that the Flask release requires a Werkzeug range admitting the resolved Werkzeug release (minimum Werkzeug 3.0.3 overall, >=3.1.0 for Flask 3.1)
- [x] 1.2 Set `aiohttp==<resolved 3.14.x>`, `flask==<resolved 3.1.x>`, and `Werkzeug==<resolved 3.1.x>` in `Bloomberg_API/pyproject.toml`, replacing `aiohttp==3.8.4`, `flask==2.2.2`, and `Werkzeug==2.2.2`; change no other pin
- [x] 1.3 Regenerate the workspace lockfile from the repository root (`uv lock`), then inspect the `uv.lock` diff: only aiohttp, Flask, Werkzeug, and their own dependencies (aiohttp: yarl, multidict, propcache, frozenlist, aiosignal, attrs, aiohappyeyeballs/async-timeout additions; Flask: blinker, itsdangerous, Jinja2, click, MarkupSafe) may move — stop and investigate if `blpapi`, `pandas`, `numpy`, or any unrelated package moved, and confirm the filelock 4.1.0 Python <3.11 entry is unchanged (explicitly out of scope)
- [x] 1.4 Run `uv sync --locked` at the workspace root and confirm it succeeds on the current Python, installing the three upgraded packages at the resolved versions

## 2. Verification

- [x] 2.1 Run the quality gate locally: `uv run ruff check Bloomberg_API Handle_BB_API tests`, `uv run ruff format --check Bloomberg_API Handle_BB_API tests`, `uv run mypy Bloomberg_API Handle_BB_API tests`, `uv run pytest --cov` — all pass (CI additionally runs the matrix on Python 3.10 and 3.11, which also proves the 3.10 wheel resolution)
- [x] 2.2 Docker smoke test: build `Bloomberg_API/Dockerfile` and start the container with `ENV=production`; confirm the Waitress `serve()` process starts the Flask app and stays up on port 5000
- [ ] 2.3 Re-query open Dependabot alerts (`severity=high`): zero open high alerts remain for aiohttp, Flask, and Werkzeug (either capitalization), exactly one high alert remains in total (the dev-only filelock py<3.11 entry, out of scope), locked versions are at or above each in-scope advisory's first patched version, and no other package's high count changed — if alert closure lags the merge scan, wait and re-query rather than treating stale counts as failure

## 3. Scope guard

- [x] 3.1 Confirm `git diff` for the implementation touches only `Bloomberg_API/pyproject.toml` and `uv.lock`; if the latest 3.x releases failed the gate and the minimum-patched fallback set from design.md Decision 1 was used instead, record that in the pull request description, along with the residual risk that the aiohttp client fetch path has no live-network test

## Workflow follow-up

- Sync the `quality-gates` delta spec to the main spec (repository workflow requires sync before archive) and update the requirement title if a future rename is desired; this change keeps the existing header for delta matching.
- Archive the change after the pull request merges and the Dependabot re-query in 2.3 reads as expected.
- Track the filelock Python <3.11 disposition (GitHub alert dismissal with reason, or a dedicated change dropping Python 3.10) as a separate follow-up.
