# Tasks

## 1. Lock spike and dependency declaration

- [ ] 1.1 Add `blpapi==3.26.11.1` to `Bloomberg_API` dependencies with an explicit `bloomberg` index (`https://blpapi.bloomberg.com/repository/releases/python/simple`, `explicit = true`) and `[tool.uv.sources] blpapi = { index = "bloomberg" }` in `Bloomberg_API/pyproject.toml`; run `uv lock` and record whether universal resolution succeeds (index placement fallback: move the `[[tool.uv.index]]` declaration to the root `pyproject.toml` if the member placement is not honored)
- [ ] 1.2 If 1.1 resolution fails for platforms without `blpapi` wheels, add `tool.uv.required-environments` (or `tool.uv.environments`, exact syntax verified against current uv docs) to the root `pyproject.toml` restricted to linux x86_64, win32 amd64, and darwin arm64, then re-run `uv lock`; verify `uv lock --check` passes and `uv.lock` contains exactly one `blpapi` at 3.26.11.1 sourced from the Bloomberg index
- [ ] 1.3 Run `uv sync --locked` and verify `blpapi` installs at 3.26.11.1 via package metadata (`importlib.metadata.version("blpapi")`; do not assert real import outside Docker — native-module CPython mismatch is expected on macOS); verify the `uv.lock` diff adds the `blpapi` subtree without upgrading unrelated pins

## 2. Python floor >=3.10

- [ ] 2.1 Raise `requires-python` to `>=3.10` in `Bloomberg_API/pyproject.toml` and `Handle_BB_API/pyproject.toml`, ruff `target-version` to `py310` and mypy `python_version` to `3.10` in the root `pyproject.toml`; verify by grep that no `>=3.9` / `py39` floor statements remain outside historical/archive text
- [ ] 2.2 Change the CI matrix oldest Python from 3.9 to 3.10 in `.github/workflows/quality-gates.yml`; verify the workflow diff shows matrix `["3.10", "3.11"]` and no other workflow change

## 3. Vendored stubs, type config, and stale text

- [ ] 3.1 Delete `Bloomberg_API/blpapi/__init__.pyi`, `message.pyi`, and `name.pyi`; remove `mypy_path = "Bloomberg_API"` and the pyscn `Bloomberg_API/blpapi/**` exclusion plus its baseline comment from the root `pyproject.toml`; verify by grep that no config references the vendored stubs
- [ ] 3.2 Update `tests/conftest.py` docstring (real `blpapi` is now lockfile-installed; tests inject the fake before import and must never import the real package) and any README/docs text describing a manual `blpapi` install or `BLPAPI_VERSION`; verify by grep for `BLPAPI_VERSION` and manual-install wording returning only archive/spec-history hits
- [ ] 3.3 Run the strict type check against the installed `blpapi` package; verify it passes. Branch: if it fails on `blpapi`-derived `Any` propagation, stop and amend the spec via the update workflow — do not silently restore the stubs

## 4. Dockerfile single install path

- [ ] 4.1 Remove the `BLPAPI_VERSION` ARG and the `uv pip install` `blpapi` step from `Bloomberg_API/Dockerfile`; verify by grep that the Dockerfile contains no `blpapi` reference and still runs `uv sync --locked`
- [ ] 4.2 Build the image (`docker compose build`) and verify the real package imports in the production environment: run `import blpapi` inside the built image (linux/amd64, Python 3.11) and confirm the locked version prints with no `ImportError`

## 5. Full gate verification

- [ ] 5.1 Run the documented local quality gate from a locked sync (lint, format check, strict mypy, pyscn, test suite); verify every check passes, including the test that imports the app with the fake `blpapi` and no live session
- [ ] 5.2 Confirm `uv sync --locked` under Python 3.9 is rejected by the new floor (resolution error naming the >=3.10 requirement); verify the error output
