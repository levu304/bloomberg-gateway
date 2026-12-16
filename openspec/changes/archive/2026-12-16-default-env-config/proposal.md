# Proposal

## Why

`Bloomberg_API/app.py:25` and `Bloomberg_API/blp1.py:19` read `config["ENV"]` at import time. On a fresh clone `ENV` is unset and no `.env.development` exists (none is committed, and `.env.*` is git- and docker-ignored), so the README quickstart (`cd Bloomberg_API && uv run python app.py`) crashes with a bare `KeyError: 'ENV'` before serving anything. Docker Compose (`ENV=production`) and the test bootstrap (`ENV=test`) mask the bug, so only new developers and non-Compose deployments hit it. GitHub issue #10.

## What Changes

- Resolve the runtime environment through one shared helper instead of `config["ENV"]` indexing: unset or empty `ENV` defaults to `development`.
- Unknown non-empty `ENV` values deliberately fall back to `development` behavior (decision recorded in design.md; the fail-fast alternative was considered and rejected).
- `ENV=production` keeps current behavior exactly: `app.py` serves via waitress and `blp1.py` targets `host.docker.internal`.
- Add `Bloomberg_API/.env.example` documenting `ENV`, its valid values, and the default, so the settings surface is discoverable without reading source.
- Note the optional `ENV` in the README quickstart; the documented command works on a fresh clone without creating any env file (given `blpapi` is present, as the README already states).

## Capabilities

### New Capabilities

- `runtime-configuration`: how the gateway resolves its runtime environment (`ENV`) at startup — defaults, fallback for unknown values, and the production-only behavior switch.

### Modified Capabilities

None. No existing spec covers runtime configuration; `quality-gates` and `request-input-validation` are unaffected.

## Impact

- Modified: `Bloomberg_API/app.py` (env resolution), `Bloomberg_API/blp1.py` (Bloomberg host selection), `Bloomberg_API/utils.py` (shared resolver), `README.md` (quickstart note).
- Added: `Bloomberg_API/.env.example`, unit/regression tests under `tests/`.
- Unchanged: `docker-compose.yaml` (`ENV=production` still selects production), `tests/conftest.py` (`ENV=test` still imports cleanly), HTTP routes, Dockerfile, dependencies, `uv.lock`.
- No breaking changes: every previously working configuration (`production`, `development`, `test`) behaves as before.
