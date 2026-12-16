# Proposal

## Why

The repository has no enforcement of anything: no linter, no type checker, no test suite, no CI. `Bloomberg_API/test.py` contains a single import line. Nothing stops a broken import, an undefined name, or a style drift from reaching `main`, and the code is deployed from `main` by image rebuild. The uv workspace now gives one lockfile and one dev environment; that same environment should be the executor of a single, layered gate.

## What Changes

- Add a root dev dependency group (`pytest`, `pytest-cov`, `mypy`, `pandas-stubs`, `ruff`, `pre-commit`) so gates run from the workspace root against the shared `.venv` and lockfile.
- Add a hand-written `Bloomberg_API/blpapi.pyi` stub plus a test-time fake `blpapi` module, so the gateway can be imported, type-checked, and tested without a Bloomberg terminal or Bloomberg credentials.
- Add `pytest` smoke tests with a coverage floor of 70% on the modules that are testable without `blpapi` (`app.py`, `utils.py`, `overrides.py`, `Handle_BB_API/*`). `blpapi`-dependent modules are coverage-excluded and documented.
- Enable `ruff` (lint + format, `target-version = py39`, line length 100) and run one whole-repo formatting pass.
- Enable `mypy --strict` on every first-party module, including `blp1.py`, `process.py`, `async_handler.py`, and `stock_info_1.py`. **BREAKING (developer workflow only)**: new code must be fully annotated or the gate rejects it.
- Add `.pre-commit-config.yaml` running ruff check, ruff format, mypy, and pytest on commit.
- Add a GitHub Actions workflow that runs the same four gates on push to `main` and on every pull request, on Python 3.9 and 3.11.

## Capabilities

### New Capabilities

- `quality-gates`: the repository's enforceable definition of "green": what runs locally on commit, what runs in CI, which Python versions, what coverage floor applies, and how `blpapi` is isolated so gates never depend on a Bloomberg terminal.

### Modified Capabilities

None. No application behavior, route, or contract changes.

## Impact

- New files: root `[dependency-groups]` in `pyproject.toml`, `Bloomberg_API/blpapi.pyi`, `tests/` (or member-level test dirs), `.pre-commit-config.yaml`, `.github/workflows/quality-gates.yml`, tool config sections in the root `pyproject.toml`.
- Modified: every first-party `.py` file (formatting pass and strict annotations). No logic changes intended.
- Unchanged: Dockerfile, `docker-compose.yaml`, runtime dependencies, HTTP surface.
- `uv.lock` changes: dev-only packages added.
- CI is public-repo GitHub Actions; no secrets, no Bloomberg package index access on runners.
