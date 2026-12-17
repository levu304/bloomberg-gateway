# Design

## Context

See proposal.md for motivation. Current state, verified in the repository:

- `waitress==2.1.2` pinned in `Bloomberg_API/pyproject.toml:12`; workspace lock at `uv.lock:1181`. Waitress is a dependency of the `bloomberg-api` workspace member only and has no transitive dependencies of its own.
- Production entrypoint: `Bloomberg_API/app.py:387` calls `serve(app, host="0.0.0.0", port=5000, threads=27)` when `ENV` is not `development`. Docker (`Bloomberg_API/Dockerfile`) runs `uv sync --locked --no-dev` and starts `app.py`, so it takes the Waitress path.
- Constraints: `requires-python = ">=3.10,<3.12"`; CI gate runs on Python 3.10 and 3.11 (`.github/workflows/quality-gates.yml`). Every dependency in `Bloomberg_API/pyproject.toml` uses an exact `==` pin.
- Waitress 3.x documents the same `serve(wsgiapp, host, port, threads)` signature and supports Python 3.9+, so 3.10/3.11 are in range (Waitress docs via Context7, `/pylons/waitress`).

Diagram (lightweight C4 container level, ASCII; assumption: container is the useful level for a dependency swap — component/code levels add nothing here):

```
+-------------------+        +------------------------+
|  Client (browser  |  HTTP  |  blp_api container     |
|  / internal tool) |------->|  Flask app served by   |
+-------------------+        |  Waitress (threads=27) |
                             +-----------+------------+
                                         |
                             Bloomberg   v
                             terminal  (blpapi)
```

## Goals / Non-Goals

**Goals:**

- Locked Waitress version at or above `3.0.1` in both the manifest and `uv.lock`, with zero open critical (and zero open Waitress high) Dependabot alerts afterwards.
- Production `serve()` path proven to start under the new version (Docker smoke), since the test suite does not cover the `__main__` serve call.

**Non-Goals:**

- Upgrading Flask, Werkzeug, aiohttp, requests, or any other pin; their alerts remain for follow-up changes.
- Adding `.github/dependabot.yml` automation.
- Any application code change.

## Decisions

**D1 — Pin the latest available 3.x exactly (`waitress==<latest 3.x>`), minimum `3.0.1`.**
Exact pins match the existing style of `Bloomberg_API/pyproject.toml` and keep `uv sync --locked` reproducible. "Latest 3.x at apply time, at least `3.0.1`" beats pinning `==3.0.1`: advisories fixed after 3.0.1 would otherwise re-open Waitress alerts immediately. Alternatives considered: `==3.0.1` (minimum patch — rejected, stale on arrival); range `>=3.0.1,<4` (rejected, breaks the file's exact-pin convention and weakens lock-only reproducibility).

**D2 — Regenerate `uv.lock` with uv; never hand-edit.**
Running the lock update from the workspace root rewrites only the Waitress entry (no transitive dependencies), and the diff stays reviewable. Hand-editing hashes in `uv.lock` is rejected: error-prone and unverifiable.

**D3 — No code change at the `serve()` call site; verify by Docker smoke.**
The `serve(app, host, port, threads)` signature is unchanged in 3.x, so `app.py` stays untouched. Because no test exercises `serve()`, verification adds a Docker build + container start smoke check on top of the normal gate (lint, mypy, pytest on 3.10/3.11). Alternative considered: replace Waitress with Flask's built-in server — rejected, development-grade server in production is a regression, not a fix.

**D4 — Requirement lands in `quality-gates`, not a new capability.**
`quality-gates` already owns enforceable merge bar requirements, including a dependency lock requirement ("blpapi version is locked in the workspace lockfile"). "No open critical Dependabot alerts" is the same kind of gate. A new `dependency-security` capability would fragment the gate.

**D5 — Critical-only scope.**
One package closes all critical alerts. The remaining high-severity stack (Flask/Werkzeug/aiohttp) needs its own change with route/async regression analysis; bundling it here under incident urgency trades a safe one-line fix for unreviewed break risk.

## Risks / Trade-offs

- [Waitress 3.x changes pipelining/invalid-request handling — that change is the CVE fix itself] → Normal HTTP/1.1 traffic is unaffected per upstream notes; Docker smoke plus full route test suite (`tests/test_routes.py`) cover the serving path short of live pipelining attacks, which are out of scope to test.
- [Latest 3.x at apply time could be newer than any tested combination] → Gate runs on both Python 3.10 and 3.11; if latest 3.x fails the gate, fall back to `3.0.1` (still patched for both advisories) and record why.
- [`uv lock` regeneration touches more than the Waitress entry if the lockfile has drifted] → Diff review before commit; only the Waitress block should change. Unexpected churn means stop and investigate, not commit blindly.
- [Docker build needs network access to PyPI and the Bloomberg index for `blpapi`] → Pre-existing constraint of `Bloomberg_API/Dockerfile`; unchanged by this change.

## Migration Plan

Single pull request: manifest pin + regenerated `uv.lock`. Rollback is reverting those two files in one commit; no data migration, no config change, no code path depends on the old version.
