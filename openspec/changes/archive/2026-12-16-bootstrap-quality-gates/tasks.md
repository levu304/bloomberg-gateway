# Tasks

## 1. Workspace tooling

- [x] 1.1 Add `[dependency-groups] dev` to root `pyproject.toml` with `pytest`, `pytest-cov`, `mypy`, `pandas-stubs==1.5.3.230321`, `ruff`, `pre-commit`; run `uv lock` and `uv sync` from the root and verify the lock resolves for Python 3.9 and 3.11 (`uv lock --python 3.9` and `uv lock --python 3.11` both succeed, single `uv.lock` unchanged in count).
- [x] 1.2 Add `[tool.ruff]` (`line-length = 100`, `target-version = "py39"`, `select = ["E", "F", "I", "W"]`), `[tool.pytest.ini_options]`, `[tool.coverage.run]`/`[tool.coverage.report]` (`fail_under = 70`, omit list from design D4), and `[tool.mypy]` (`strict = true`, `python_version = "3.9"`, `mypy_path` for the local stub) to root `pyproject.toml`; verify `uv run ruff --version`, `uv run mypy --version`, `uv run pytest --version` all execute inside the workspace venv.
- [x] 1.3 Verify the dev group does not leak into the image: rebuild container per `docker-compose.yaml` and confirm `uv sync --locked --no-dev` in the Dockerfile still succeeds with the updated lock.

## 2. `blpapi` isolation

- [x] 2.1 Add `Bloomberg_API/blpapi.pyi` typing `Session`, `SessionOptions`, `Event` constants used by the code, `Name`, `Names` constants used by the code, `SubscriptionList`, and `Any`-typed message/element accessors; verify `uv run mypy --strict Bloomberg_API/blp1.py` reports `blpapi` as typed (no "missing stubs" / "has no attribute" errors for these symbols).
- [x] 2.2 Add `tests/conftest.py` that prepends `Bloomberg_API` and `Handle_BB_API` to `sys.path`, sets `ENV=test`, and installs the fake `blpapi` module into `sys.modules` before collection; verify with a minimal `tests/test_imports.py` that `import app` succeeds and `app.app.url_map` contains 16 rules.
- [x] 2.3 Confirm no test path installs or imports real `blpapi`: run `uv run pytest` with the package absent from the venv and verify the suite executes (no skips reported for missing `blpapi`).

## 3. Formatting pass

- [x] 3.1 Run `uv run ruff format` over `Bloomberg_API`, `Handle_BB_API`, `tests`; verify `uv run ruff format --check` exits 0 and `uv run ruff check` reports no errors.
- [x] 3.2 Create `.git-blame-ignore-revs` with the formatting commit hash and document its use in the commit message; verify `git config blame.ignoreRevsFile .git-blame-ignore-revs` makes `git blame` skip the reformat commit.

## 4. Tests and coverage floor

- [x] 4.1 Add route smoke tests that monkeypatch `app.ApiBB` with a fixture returning canned data and assert status plus response body for each of the 16 routes; verify `uv run pytest tests/test_routes.py` passes and each route handler is exercised.
- [x] 4.2 Add unit tests for `Bloomberg_API/utils.py` (`fmt_dt`, `_to_gen_` and other exported helpers), `Bloomberg_API/overrides.py` (`proc_elms`, `proc_ovrds` mapping), and `Handle_BB_API/utils.py`; verify `uv run pytest tests/` passes.
- [x] 4.3 Verify the coverage gate: `uv run pytest --cov` reports at or above 70% on the scoped surface, and a temporary deletion of one route test drops it below 70% so `fail_under` fails the run (restore the test afterwards).

## 5. Strict type checking

- [x] 5.1 Annotate `Bloomberg_API/app.py`, `utils.py`, `overrides.py`, `stock_info_1.py`, `stock_info.py`, `script.py`, and all `Handle_BB_API/*.py`; verify `uv run mypy --strict` passes on those files with no `# type: ignore`.
- [x] 5.2 Annotate `Bloomberg_API/blp1.py`, `process.py`, `async_handler.py` against the stub surface; verify `uv run mypy --strict Bloomberg_API` passes with any suppression limited to a single line and justified by comment.
- [x] 5.3 Add narrow `[[tool.mypy.overrides]]` entries only for third-party packages that ship no types (e.g. `dotenv`); verify `uv run mypy Bloomberg_API Handle_BB_API tests` passes and no global `ignore_missing_imports` is set.

## 6. Commit hooks

- [x] 6.1 Add `.pre-commit-config.yaml` with `astral-sh/ruff-pre-commit` (`ruff-check --fix`, `ruff-format`, pinned tags) and local hooks (`uv run mypy ...`, `uv run pytest`, `pass_filenames: false`); verify `uv run pre-commit run --all-files` passes on a clean tree.
- [x] 6.2 Verify blocking behavior: stage a file with an unused import and a failing assertion, attempt `git commit`, and confirm pre-commit rejects it and names the failing hook (unstage the experimental changes afterwards).
- [x] 6.3 Document the local gate in `README.md` (`uv sync`, `uv run pre-commit run --all-files`, individual commands); verify every command in the section runs exactly as written.

## 7. CI workflow

- [x] 7.1 Add `.github/workflows/quality-gates.yml` triggered on `pull_request` and `push` to `main`, matrix `["3.9", "3.11"]`, `fail-fast: false`, steps: checkout, `astral-sh/setup-uv`, `uv sync --locked`, `ruff check`, `ruff format --check`, `mypy`, `pytest --cov`; verify YAML parses (`python -c "import yaml; yaml.safe_load(open(...))"` or `gh workflow view`) and step names match the local commands.
- [x] 7.2 Verify on a throwaway branch and PR: both matrix jobs pass; a commit adding an undefined name fails `mypy` and one adding an unformatted file fails `format --check` (revert the probes afterwards).
- [x] 7.3 Confirm the workflow uses no secrets and read-only permissions; verify `permissions: contents: read` is present and `env` contains no credentials.

## 8. Integration

- [x] 8.1 Run the full local gate from a clean clone (`uv sync`, `uv run pre-commit run --all-files`) and verify it matches CI results on the same commit.
- [x] 8.2 Mark the `quality-gates` job as a required status check on `main`; verify a PR with a deliberately failing gate cannot merge (close the probe PR afterwards).

## Workflow follow-up

- Archive the change after the required check is enabled and the first green run on `main` is observed.
- Run `openspec sync` before archiving, per project config.
