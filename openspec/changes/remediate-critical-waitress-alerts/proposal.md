# Proposal

## Why

Dependabot reports 2 open critical alerts, both GHSA-9298-4cf8-g4wj (CVE-2024-49768, Waitress HTTP pipelining race condition), one per manifest (`Bloomberg_API/pyproject.toml`, `uv.lock`). Waitress `2.1.2` is the production WSGI server (`Bloomberg_API/app.py:387`), so the vulnerable version serves production traffic whenever `ENV` is not `development`. The same upgrade also closes 2 high alerts (GHSA-3f84-rpwh-47g6, CVE-2024-49769).

## What Changes

- Upgrade `waitress==2.1.2` to the latest available 3.x release (minimum `3.0.1`, the first patched version) in `Bloomberg_API/pyproject.toml`, keeping the exact-pin style used by every dependency in that file.
- Regenerate the workspace `uv.lock` so the locked Waitress version matches the manifest.
- Add a `quality-gates` requirement: no open critical Dependabot alert may remain against a runtime dependency on `main`.
- Verify with the full quality gate (Python 3.10 and 3.11) and a Docker smoke test that the production `serve()` entrypoint starts.

No other dependency changes. Flask, Werkzeug, aiohttp, and requests keep current pins; their high/medium/low alerts are out of scope for this change.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `quality-gates`: add a requirement that runtime dependencies carry no open critical Dependabot alerts.

## Impact

- `Bloomberg_API/pyproject.toml` — one pin line (`waitress`).
- `uv.lock` — regenerated; Waitress has no dependencies of its own, so no transitive churn is expected beyond the Waitress entry.
- `Bloomberg_API/Dockerfile` — no change required; `uv sync --locked --no-dev` picks up the new lock.
- CI (`.github/workflows/quality-gates.yml`) — no workflow change; existing sync/lint/typecheck/test matrix covers verification, plus a manual Docker smoke test.
- No API, route, or behavior change: `waitress.serve(app, host=..., port=..., threads=...)` call site is unchanged.
