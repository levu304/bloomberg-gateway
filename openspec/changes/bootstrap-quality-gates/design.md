# Design

## Context

See `proposal.md` - Why. Constraints that shape the approach:

- Workspace: `uv` with one `uv.lock` at root, members `Bloomberg_API` (installable, `blpapi` not locked) and `Handle_BB_API` (`package = false`). Local env: Python 3.11.17, `uv` 0.12.10. Supported range `>=3.9`; `pandas==1.5.3` and `aiohttp==3.8.4` have wheels only up to 3.11.
- `blpapi` is installed only inside the Docker image from Bloomberg's package index. It is intentionally absent from `uv.lock`.
- `app.py` reads `ENV` from `.env.development` merged with the environment at import time; no `.env*` file is committed, so import raises `KeyError` unless `ENV` is set.
- `app.py`, `blp1.py`, `process.py`, `async_handler.py` import `blpapi`; `Handle_BB_API/*` scripts use `requests` + `pandas` only.
- Repository is public on GitHub; CI cannot hold Bloomberg credentials and should not depend on Bloomberg's package index.
- `Bloomberg_API/test.py` contains one import line and is not a test module under any test runner.

## Goals / Non-Goals

**Goals:**

- One command surface that runs lint, format check, strict type check, and tests; identical locally and in CI.
- Strict typing across all first-party modules, with `blpapi` gaps bridged by a committed stub.
- A 70% coverage floor that measures a surface reachable without a terminal.
- Low-latency commit hooks and a two-version CI matrix.

**Non-Goals:**

- Changing any HTTP route, response shape, or runtime dependency.
- Touching `Dockerfile`, `docker-compose.yaml`, or the deployed image contract.
- Faking `blpapi` deeply enough to unit-test `blp1.py`/`async_handler.py` internals (excluded from coverage; still imported and type-checked).
- Adding security scanning, dependency audit, or release automation.
- Fixing the existing error-handling behavior of routes (`jsonify(str(e))` with 200). Out of scope for a gate bootstrap.

## Decisions

### D1: Dev dependencies at the workspace root

Root `pyproject.toml` gains `[dependency-groups] dev` with `pytest`, `pytest-cov`, `mypy`, `pandas-stubs`, `ruff`, `pre-commit`. `uv lock` folds the root group into the single workspace lock; `uv sync` from root installs them into the root `.venv`.

- Alternatives: per-member dev groups - duplicates the tool list and forces `--package`/`--group` juggling for commands that span members; `requirements-dev.txt` - reintroduces the drift the uv bootstrap removed.

### D2: `blpapi` is faked at test time and stubbed for mypy

- `tests/conftest.py` installs a fake `blpapi` module into `sys.modules` (with `Session`, `SessionOptions`, `Event` constants, `Name`, `Names`, `SubscriptionList`, loose `Any`-ish members) and sets `ENV` before any test imports `app`. Source modules are not modified to accommodate testing.
- `Bloomberg_API/blpapi.pyi` gives mypy a typed surface for the same symbols (uses 39 call sites; `Event`, `Name`, `Names`, `Session*`, `SubscriptionList` plus message/element accessors typed as `Any`). `.pyi` files are not importable at runtime, so production imports are unaffected.
- Alternatives: installing `blpapi` in CI from Bloomberg's index - needs an unpublished-license install on a public runner, adds a network dependency; `pytest.importorskip("blpapi")` - silently skips the whole suite on CI, which is worse than no gate; monkeypatching `sys.modules` per test file - duplicated stub maintenance.

### D3: Strict mypy over every first-party module

`[tool.mypy]` sets `strict = true`, `python_version = "3.9"`, and a `mypy_path` that resolves the local `blpapi.pyi`. `pandas-stubs==1.5.3.230321` (verified release) supplies pandas types; third-party gaps that remain (e.g. `dotenv`) get one narrow `[[tool.mypy.overrides]]` entry each rather than a global `ignore_missing_imports`. Annotation work lands as a separate commit from the formatting pass so review diffs stay legible.

- Alternatives: a ratchet with `blp1.py` exempted - rejected by the user; annotation pass is the cost of strict everywhere.
- Alternative: `--strict` without `pandas-stubs` - pandas calls degrade to `Any`, defeating the point on the files with the most logic.

### D4: Scoped coverage, fail under 70

`[tool.coverage.run] source = ["Bloomberg_API", "Handle_BB_API"]` with `omit` for `blp1.py`, `process.py`, `async_handler.py`, `stock_info.py`, `stock_info_1.py`, `script.py`, `test.py`. Those modules require a live session; measuring them at 0% would dilute the number and make the floor meaningless. The omit list is documented in the config with the terminal reason.

- Alternatives: global floor of 25% - accepted number would hide 1400 unexecuted lines; no floor - user chose a gate.

### D5: `ruff` for both lint and format, whole-repo pass

`[tool.ruff] line-length = 100, target-version = "py39"`, rules `E`, `F`, `I`, `W`; `ruff format` as the single formatter. One formatting commit reformats every first-party file; no rules that force semantic rewrites of legacy code (`UP`, `B`) in this change.

- Alternatives: `black` + `flake8` + `isort` - three tools, three configs, slower hooks; `line-length` 88 - reflows more of the existing 100+ column code for no benefit.

### D6: Root `tests/` directory with path setup in `conftest.py`

Tests live at `tests/` in the repository root and `conftest.py` prepends `Bloomberg_API` and `Handle_BB_API` to `sys.path` (the modules are flat scripts, not a package). This keeps one test tree for both members and matches the root-level gate command.

- Alternatives: `Bloomberg_API/tests/` - splits the tree and still needs a second path for `Handle_BB_API`; converting modules to packages - runtime change, out of scope.

### D7: Pre-commit framework, four hooks

`.pre-commit-config.yaml`: `astral-sh/ruff-pre-commit` (`ruff-check --fix`, `ruff-format`), then two local hooks with `pass_filenames: false` running `uv run mypy Bloomberg_API Handle_BB_API tests` and `uv run pytest`. Revisions pinned to released tags at implementation time.

- Alternatives: a hand-rolled `.git/hooks/pre-commit` - unversioned, not shareable, no partial-file staging behavior.

### D8: GitHub Actions, matrix 3.9 + 3.11

`.github/workflows/quality-gates.yml` triggers on `pull_request` and `push` to `main`. Steps: checkout, `astral-sh/setup-uv`, `uv sync --locked`, then `ruff check`, `ruff format --check`, `mypy`, `pytest --cov` with the floor. Matrix `["3.9", "3.11"]`; `fail-fast: false` so both versions report. No secrets, no Bloomberg index access.

- Alternatives: single 3.11 job - faster but violates the supported-range requirement in the spec; running the full suite on 3.10 as well - no known behavioral difference between 3.9 and 3.10, matrix stays at the ends.

### D9: Gate pipeline shape

```
+-----------------------------+        +----------------------------------+
| Developer workstation       |        | GitHub Actions runner (public)   |
|                             |        |                                  |
|  git commit                 |        |  push / pull_request              |
|      |                      |        |      |                           |
|      v                      |        |      v                           |
|  +------------------------+ |        |  +-----------------------------+  |
|  | pre-commit             | |        |  | quality-gates workflow      |  |
|  |  ruff check --fix      | |        |  |  uv sync --locked           |  |
|  |  ruff format           | |        |  |  ruff check                 |  |
|  |  mypy (strict)         | |        |  |  ruff format --check        |  |
|  |  pytest                | |        |  |  mypy (strict)              |  |
|  +------------------------+ |        |  |  pytest --cov (floor 70)    |  |
|      |                      |        |  +--------------+--------------+  |
|      v                      |        |                 |                 |
|  workspace .venv            |        |                 v                 |
|  (uv sync, one lock)        |        |          pass / fail job         |
+-----------------------------+        +----------------------------------+
              |                                         |
              |  same commands, same workspace venv     |
              +-----------------------------------------+

  Test/runtime isolation:
    tests/conftest.py --(fake module in sys.modules)--> blpapi   (never installed)
    Bloomberg_API/blpapi.pyi --(types only)----------> mypy      (never executed)
    coverage surface: app.py, utils.py, overrides.py, Handle_BB_API/*
    coverage omitted: blp1.py, process.py, async_handler.py, stock_info*.py, script.py
```

Boundaries: local hook and CI are two executors of one command list; the only environment difference is the fake `blpapi` module present in both. Real `blpapi` remains a deployment-only concern.

## Risks / Trade-offs

- [Fake `blpapi` diverges from real API] -> Fake is replaced when `BLPAPI_VERSION` in the Dockerfile changes; a comment in `conftest.py` points at the Dockerfile arg. Real-terminal verification stays a manual release step.
- [Strict annotation pass accidentally changes behavior] -> Annotation and formatting land as separate commits; tests exist before the annotation pass; no logic edits allowed in the annotation commit.
- [Coverage floor unreachable with smoke tests] -> Route tests monkeypatch `ApiBB`; `app.py`, `utils.py`, `overrides.py` are thin. If 70% is short at implementation, raise test coverage, not lower the floor - the floor is a spec requirement.
- [`pandas-stubs==1.5.3.230321` conflicts with `numpy==1.26.4` typing] -> Resolve at `uv lock`; if incompatible, pick the highest `1.5.3.*` stub release that locks. Stub pins do not affect the runtime lock's install set beyond dev.
- [Whole-repo format commit obscures blame] -> Land it alone with a `.git-blame-ignore-revs` entry pointing at the formatting commit.
- [Pre-commit bypassed] -> CI is the required check; hook is convenience only.
- [Public runner runs untrusted PR code] -> Workflow uses no secrets and default read-only token; nothing to exfiltrate.

## Migration Plan

1. Land tooling config, stub, fake module, tests, and formatted code in ordered commits (format alone; then annotations; then tests/config).
2. Enable the workflow; confirm green on 3.9 and 3.11 on a throwaway PR.
3. Mark the workflow job as a required status check on `main`.
4. Rollback: delete or disable the workflow file, remove the required check. No runtime artifact depends on this change.
