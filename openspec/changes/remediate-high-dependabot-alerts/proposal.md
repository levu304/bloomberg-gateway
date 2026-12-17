# Proposal

## Why

Dependabot reports 37 open high-severity alerts (19 unique GHSA) against runtime dependencies: aiohttp 3.8.4 (15 unique, patched in 3.14.4), Werkzeug 2.2.2 (2 unique, patched in 3.0.3 / 2.2.3), and Flask 2.2.2 (1 unique, patched in 2.2.5), each counted once per manifest (`Bloomberg_API/pyproject.toml`, `uv.lock`). Flask/Werkzeug serve production traffic through Waitress, and aiohttp is the outbound client in `stock_info_1.py`; all three pins date from 2022 and sit far behind their first patched versions. The archived `remediate-critical-waitress-alerts` change closed the critical tier and explicitly deferred these high alerts.

## What Changes

- Upgrade `aiohttp==3.8.4` to the latest available 3.14.x release (minimum `3.14.4`, the highest first-patched version across its high advisories) in `Bloomberg_API/pyproject.toml`, keeping the exact-pin style.
- Upgrade `flask==2.2.2` and `Werkzeug==2.2.2` together to the latest available 3.1.x releases (minimums: Flask 3.x line, Werkzeug `3.0.3`). The pair must move together: Werkzeug's debugger advisory (GHSA-2g68-c3qc-8985) is patched only in Werkzeug 3.0.3+, and Flask 3.1 requires Werkzeug >=3.1.0, so a 2.x-line Werkzeug bump cannot close the high tier.
- Regenerate the workspace `uv.lock` so locked versions match the manifest. Transitive churn is expected only from these three packages' own dependencies (aiohttp: yarl, multidict, propcache, frozenlist, aiosignal, attrs, aiohappyeyeballs; Flask: blinker, itsdangerous, Jinja2, click, MarkupSafe).
- Modify the `quality-gates` requirement: runtime dependencies shall carry no open Dependabot alert of critical **or high** severity (was critical only).
- Verify with the full quality gate (Python 3.10 and 3.11), a Docker smoke test, and a Dependabot re-query showing zero open high alerts for aiohttp, Flask, and Werkzeug.

Out of scope: the one remaining high alert, filelock 4.1.0 (GHSA-v4x8-3wr5-3wq8, patched in 4.2.1). Filelock is a dev-only transitive dependency (via virtualenv/pre-commit), locked at 4.1.0 only on the Python <3.11 resolution branch; every filelock release from 4.2.1 onward requires Python >=3.11, so no patched version exists for the project's 3.10 floor. It is not installed by the production `uv sync --locked --no-dev`, so it does not block the runtime high bar; dropping Python 3.10 or dismissing the alert is a separate decision. Medium/low alerts on other packages (requests, python-dotenv) are also out of scope.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `quality-gates`: the "no open critical Dependabot alerts" requirement becomes "no open critical or high Dependabot alerts" for runtime dependencies, with the dev-only-transitive exclusion made explicit.

## Impact

- `Bloomberg_API/pyproject.toml` — three pin lines (`aiohttp`, `flask`, `Werkzeug`).
- `uv.lock` — regenerated; transitive changes limited to dependencies of the three upgraded packages.
- `Bloomberg_API/Dockerfile` — no change required; `uv sync --locked --no-dev` picks up the new lock.
- CI (`.github/workflows/quality-gates.yml`) — no workflow change; the existing sync/lint/typecheck/test matrix on Python 3.10 and 3.11 covers verification, plus a manual Docker smoke test.
- No API, route, or behavior change expected: the used Flask surface (`Flask`, `Response`, `jsonify`, `request`, `@app.route`, `test_client` in tests) and aiohttp surface (`ClientSession`, `session.get`, `raise_for_status`, `response.json`) are stable across the target versions.
