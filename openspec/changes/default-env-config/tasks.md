# Tasks

## 1. Shared ENV resolver

- [x] 1.1 Add a resolver helper to `Bloomberg_API/utils.py` that maps a config mapping to `"production"` only for the exact `ENV=production`, and to `"development"` for unset, empty, `None`, `development`, `test`, and any unknown value. Verify with new unit tests in `tests/test_units.py` covering each of those inputs (plain dicts, no `blpapi` import) passing under `uv run pytest tests/test_units.py`.
- [x] 1.2 Add a regression test proving `app` imports with `ENV` removed from the environment and no `.env.development` present (fake `blpapi` from `tests/conftest.py`), asserting the resolved environment is `development`. Verify with `uv run pytest tests/test_imports.py` passing, including the existing route-count test.

## 2. Wire the resolver into both entry modules

- [x] 2.1 In `Bloomberg_API/app.py`, replace the `config["ENV"]` subscript and the `env` defaulting block with a call to the helper; in `Bloomberg_API/blp1.py`, replace the `config["ENV"]` subscript in the `blpHost` selection with a call to the helper. Verify no `config["ENV"]` remains via `grep -rn 'config\["ENV"\]' Bloomberg_API/app.py Bloomberg_API/blp1.py` returning nothing, and `uv run pytest tests/test_imports.py` still passes.
- [x] 2.2 Assert production behavior is preserved: with `ENV=production`, the resolved environment in `app` is `production` and `blp1.blpHost` is `host.docker.internal`; with `ENV` unset, `blpHost` is `localhost`. Verify via the regression test from 1.2 extended (or a reload-based test) passing under `uv run pytest`.

## 3. Documentation

- [x] 3.1 Add `Bloomberg_API/.env.example` documenting `ENV=development` as the default, the recognized values (`development`, `production`, `test`), and that no env file is required to run. Verify the file exists, is not git-ignored (`git check-ignore Bloomberg_API/.env.example` exits non-zero / no match), and contains only the `ENV` documentation.
- [x] 3.2 Add a short note to the README quickstart stating `ENV` is optional and defaults to `development`, pointing at `.env.example`. Verify the documented command `cd Bloomberg_API && uv run python app.py` is unchanged and needs no env file (import-level verification from 1.2; full server start requires `blpapi`, per existing README caveat).

## 4. Quality gate

- [x] 4.1 Run the full local gate from the repo root: `uv run ruff check`, `uv run ruff format --check`, `uv run mypy Bloomberg_API Handle_BB_API tests`, `uv run pytest --cov`. Verify all four pass, including the 70% coverage floor on the measured surface.

## Workflow follow-up

- Sync the `runtime-configuration` delta spec to the main specs before archiving, per `openspec/config.yaml` archive guidance.
- Archive the change after review and implementation are complete, and reference GitHub issue #10 in the closing commit/PR.
