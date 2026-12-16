# Tasks

## 1. Lock spike and dependency declaration

- [x] 1.1 Add `blpapi==3.26.11.1` to `Bloomberg_API` dependencies with an explicit `bloomberg` index (`https://blpapi.bloomberg.com/repository/releases/python/simple`, `explicit = true`) and `[tool.uv.sources] blpapi = { index = "bloomberg" }` in `Bloomberg_API/pyproject.toml`; run `uv lock` and record whether universal resolution succeeds (index placement fallback: move the `[[tool.uv.index]]` declaration to the root `pyproject.toml` if the member placement is not honored)
- [x] 1.2 If 1.1 resolution fails for platforms without `blpapi` wheels, add `tool.uv.required-environments` (or `tool.uv.environments`, exact syntax verified against current uv docs) to the root `pyproject.toml` restricted to linux x86_64, win32 amd64, and darwin arm64, then re-run `uv lock`; verify `uv lock --check` passes and `uv.lock` contains exactly one `blpapi` at 3.26.11.1 sourced from the Bloomberg index
- [x] 1.3 Run `uv sync --locked` and verify `blpapi` installs at 3.26.11.1 via package metadata (`importlib.metadata.version("blpapi")`; do not assert real import outside Docker — native-module CPython mismatch is expected on macOS); verify the `uv.lock` diff adds the `blpapi` subtree without upgrading unrelated pins

## 2. Python floor >=3.10

- [x] 2.1 Raise `requires-python` to `>=3.10` in `Bloomberg_API/pyproject.toml` and `Handle_BB_API/pyproject.toml`, ruff `target-version` to `py310` and mypy `python_version` to `3.10` in the root `pyproject.toml`; verify by grep that no `>=3.9` / `py39` floor statements remain outside historical/archive text
- [x] 2.2 Change the CI matrix oldest Python from 3.9 to 3.10 in `.github/workflows/quality-gates.yml`; verify the workflow diff shows matrix `["3.10", "3.11"]` and no other workflow change

## 3. Vendored stubs, type config, and stale text

- [x] 3.1 Delete `Bloomberg_API/blpapi/__init__.pyi`, `message.pyi`, and `name.pyi`; remove the pyscn `Bloomberg_API/blpapi/**` exclusion plus its baseline comment from the root `pyproject.toml`; retain `mypy_path = "Bloomberg_API"` only for sibling bare imports and add a `blpapi`-only `no_implicit_reexport = false` mypy override (amended after spike: stubs deleted, installed-package types used); verify by grep that no config references the vendored stubs
- [x] 3.2 Update `tests/conftest.py` docstring (real `blpapi` is now lockfile-installed; tests inject the fake before import and must never import the real package) and any README/docs text describing a manual `blpapi` install or `BLPAPI_VERSION`; verify by grep for `BLPAPI_VERSION` and manual-install wording returning only archive/spec-history hits
- [x] 3.3 Fix call sites to the installed package's real types (`str` → `blpapi.Name(...)` arguments in `blp1.py`, `async_handler.py`, `process.py`; event handlers return `None`; guard the `CorrelationId | None` dereference; test fakes normalize `Name` args via `str(...)`), then run the strict type check against the installed `blpapi` package and verify it passes — do not restore the stubs

## 4. Dockerfile single install path

- [x] 4.1 Remove the `BLPAPI_VERSION` ARG and the `uv pip install` `blpapi` step from `Bloomberg_API/Dockerfile`; verify by grep that the Dockerfile contains no `blpapi` reference and still runs `uv sync --locked`
- [x] 4.2 Build the image (`docker compose build`) and verify the real package imports in the production environment: run `import blpapi` inside the built image (linux/amd64, Python 3.11) and confirm the locked version prints with no `ImportError`

## 5. Full gate verification

- [x] 5.1 Run the documented local quality gate from a locked sync (lint, format check, strict mypy, pyscn, test suite); verify every check passes, including the test that imports the app with the fake `blpapi` and no live session
- [x] 5.2 Confirm `uv sync --locked` under Python 3.9 is rejected by the new floor (resolution error naming the >=3.10 requirement); verify the error output

## 6. Review findings (PR #54 OCR delegate review)

- [x] 6.1 Wrap the remaining bare-`str` element accessors in `blpapi.Name(...)`: `blp1.py` historical loop (`getElementAsString(Name("security"))`, `hasElement`/`getElement` with `Name(field)`), `blp1.py` market-data loop (`msg.hasElement`/`getElement` with `Name(fld)`), and `async_handler.py` tick loop (`item.getElementAsString(Name("type"))`); verify by grep that no bare-string or bare-variable `hasElement`/`getElement`/`getElementAsString` call remains in `Bloomberg_API` outside comments
- [x] 6.2 Guard the remaining `CorrelationId` dereference in `blp1.py` market-data loop (same `cid is not None` pattern as `process.py`), so a missing correlation id cannot raise or silently drop the tick via the surrounding `except`
- [x] 6.3 Pin the new branches in tests: let the test fake express `correlationId()` returning `None` and add the DataLoss-without-correlation-id scenario from the spec delta; make `FakeRequest.set`/`append` assert the recorded argument is a `Name` instance (not only normalize via `str(...)`) so bare-`str` regressions on test-driven paths fail the suite
- [x] 6.4 Cap `requires-python` to `>=3.10,<3.12` in both members and re-run `uv lock`; verify `uv lock --check` passes, sync under Python 3.12 is rejected at resolution, and sync under 3.10/3.11 still resolves with no unrelated pin changes
- [x] 6.5 Re-run the full local quality gate from a locked sync (lint, format check, strict mypy, pyscn, test suite); verify every check passes and update the PR body verification counts if they change

## 7. Second review findings (commit 293c6f0 OCR delegate review)

- [x] 7.1 Pin the market-data guard in tests: extend `ScriptedSession` with `subscribe`/`unsubscribe` no-ops if missing, drive one `SUBSCRIPTION_DATA` scripted event carrying a message with `has_correlation_id=False` and a non-null requested field element, and assert `get_market_data` yields a row with `TICKER` as `None` without raising; `Name(fld)` wrapping remains pinned by strict mypy (fakes normalize via `str(...)`)
- [x] 7.2 Make `TickItem.getElementAsString` assert the argument is a `blpapi.Name` before lookup (`tests/test_core.py:399`), mirroring `FakeRequest`, so a bare-`str` regression in the tick loop fails the suite
- [x] 7.3 Annotate `FakeRequest.set`/`append` name parameters as `blpapi.Name` (`tests/test_core.py:198,202`) to match the assertions added at `:199,203`
- [x] 7.4 Re-run the full local quality gate from a locked sync; verify every check passes and update the PR body verification counts if the test count changes

## 8. Third review findings (commit da0d6d4 OCR delegate review)

- [x] 8.1 Make `test_get_market_data_without_correlation_id_yields_none_ticker` terminate deterministically: take the first row with `next()`, then close the generator via `cast(Any, rows).close()` so the `finally: unsubscribe` path runs regardless of fake queue state; drop reliance on `ScriptedSession` queue-exhaustion `AssertionError` (and the `maxEvents=1` loop-back into `nextEvent`); keep row-equality and subscribe/unsubscribe assertions unchanged
- [x] 8.2 Re-run the full local quality gate from a locked sync; verify every check passes and update the PR body verification counts only if the test count changes
