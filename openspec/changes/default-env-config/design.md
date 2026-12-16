# Design

## Context

Current state (verified in source):

- `Bloomberg_API/app.py:21-26` builds `config = {**dotenv_values(".env.development"), **os.environ}`, defaults `env = "development"`, then switches `env` to `config["ENV"]` only when it equals `"production"`. The `config["ENV"]` subscript raises `KeyError` when `ENV` is absent from both the dotenv file and the process environment (issue #10).
- `Bloomberg_API/blp1.py:15-20` repeats the same config build and subscript to choose `blpHost` (`host.docker.internal` in production, `localhost` otherwise). The config-loading block is already duplicated in both modules.
- Only three `ENV` values exist in the project today: `production` (`docker-compose.yaml`), `test` (`tests/conftest.py` `setdefault`), and the literal default `"development"` in `app.py`. No code branches on `development` or `test` by name; `app.py:386` branches on the resolved `env` variable (`development` → Flask dev server, else waitress), and `blp1.py` branches on `production` only.
- A missing `.env.development` is not an error: `dotenv_values` yields an empty mapping, which is why the failure surfaces as `KeyError` rather than a file error.
- `.gitignore` and `.dockerignore` already exempt `!.env.example`, so a committed example file needs no ignore-file changes. `utils.py` is an existing, coverage-measured module imported by `blp1.py` and exercised by `tests/test_units.py`; it does not import `blpapi`.

Diagram assumptions (lightweight C4-inspired component view of existing code; one container, component level only — the change is local to startup configuration, so context/container/deployment levels add no information):

```mermaid
flowchart LR
    subgraph Bloomberg_API process
        CFG["config dict<br/>dotenv_values('.env.development') + os.environ"]
        RES["utils.resolve_env(config)"]
        APP["app.py<br/>env → dev server / waitress branch"]
        BLP["blp1.py<br/>blpHost → localhost / host.docker.internal"]
        CFG --> RES
        RES --> APP
        RES --> BLP
    end
    ENV["ENV from environment,<br/>Compose, or .env.development"] --> CFG
```

- Boundary: resolution happens once at import in each entry module; no request-time config reads exist.
- Responsibility: one shared resolver owns the `ENV → development|production` mapping; `app.py` and `blp1.py` only consume its result.
- Open questions: none blocking. The unknown-value behavior was decided with the user before authoring (see D1).

## Goals / Non-Goals

**Goals:**

- Importing `app`/`blp1` never raises `KeyError` for a missing `ENV`, on a fresh clone or otherwise.
- Exactly one definition of the resolution rule, shared by both modules, with unit tests that need no `blpapi`.
- Discoverable documentation of `ENV` (example file + README note) without requiring any env file to run.

**Non-Goals:**

- No new configuration system, settings library, or env-file discovery changes. The `.env.development` relative-path loading is pre-existing behavior and stays.
- No validation framework and no changes to `docker-compose.yaml`, the Dockerfile, or dependencies.
- No fix for the separate fact that local runs still need `blpapi` installed; the README already states this and issue #10 scopes its acceptance to "with blpapi present".

## Decisions

### D1: Unknown `ENV` values fall back to `development` (user decision)

Unset/empty/unknown → `development`; only the exact string `production` selects production behavior. This was put to the user as an explicit choice (fail-fast vs fallback) because it is externally observable, and the user chose fallback.

- Alternative considered: fail fast on unknown values with an error naming the bad value and the valid set. Rejected by the user for this change; it would also require allowlisting `test` so the test bootstrap keeps working. Recorded risk under Risks/Trade-offs.
- Case/whitespace normalization (e.g. accepting `Production`) is deliberately not added: every current setter uses exact lowercase values, and with fallback semantics an unrecognized casing safely lands on `development` rather than erroring.

### D2: One shared resolver in `utils.py`, not duplicated inline logic

Add a small `resolve_env`-style helper to `Bloomberg_API/utils.py` that takes the merged `config` mapping and returns `"production"` or `"development"`. `blp1.py` already imports `utils`; `app.py` gains one import. Both `config["ENV"]` subscripts are replaced by calls to this helper.

- Alternative: inline `config.get("ENV") == "production"` in both files. Smaller diff, but preserves the existing duplication that produced this bug in two places; the two copies can drift again. Rejected.
- Alternative: a new dedicated config module. Cleaner separation, but a new file plus coverage-surface bookkeeping for a three-line rule; `utils.py` already sits in the measured surface and is tested without `blpapi`. Rejected as over-scoped (ponytail: reuse the existing module).
- The helper accepts the mapping rather than reading `os.environ` itself, so unit tests pass plain dicts (`{}`, `{"ENV": ""}`, `{"ENV": "staging"}`, `{"ENV": "production"}`) with no environment patching and no `blpapi` import. A `None` value from `dotenv_values` (bare key in the env file) also resolves to `development`.

### D3: `Bloomberg_API/.env.example` is the documented example

The code reads `.env.development` relative to the working directory, and the README run command executes inside `Bloomberg_API/`, so the example belongs next to the code that consumes it. It documents `ENV=development`, the recognized values, and the default. Both ignore files already exempt `.env.example` from `.env.*` exclusion, so no ignore changes are needed; the file is committed as-is and is never read by the application.

- Alternative: repo-root `.env.example`. Rejected: nothing at the root reads an env file, and a root example invites copying to the wrong directory name (`.env`), which the code never loads.

### D4: Tests target the resolver unit plus one no-ENV import regression

Unit tests in `tests/test_units.py` cover every resolution branch. One regression test proves importing `app` (with the fake `blpapi` from `conftest.py`) succeeds with `ENV` removed from the environment and no `.env.development` present — the exact issue #10 failure. Production-branch behavior is asserted on the resolved value / `blpHost` after reload with `ENV=production`, not by starting a server.

## Risks / Trade-offs

- Accepted risk (D1): a production typo such as `productionn` silently falls back to development behavior — `localhost` Bloomberg host, Flask dev branch — instead of failing loudly. This is the user-selected trade-off; mitigation is limited to the example file and README documenting the exact value, since adding a warning log was not requested. Revisit if a misconfigured deployment ever costs an incident.
- The config dict construction (`dotenv_values(".env.development")` relative to CWD) is unchanged, so running from a different working directory still silently finds no env file. The new default makes that harmless for `ENV`; other future keys would inherit the same caveat. Out of scope.
- `blp1.py` remains coverage-excluded (it needs `blpapi`); its wiring is verified through the import regression test and the production reload assertion rather than coverage.
