# Design

## Context

See proposal.md for motivation. Current state, verified against the GitHub Dependabot API and PyPI metadata on 2026-12-17:

- Open alerts: 196 total (0 critical, 37 high, 96 medium, 63 low). Direct runtime pins in `Bloomberg_API/pyproject.toml`: `aiohttp==3.8.4`, `flask==2.2.2`, `Werkzeug==2.2.2`, all from 2022. Each advisory is reported twice (manifest `Bloomberg_API/pyproject.toml` and `uv.lock`).
- Workspace constraint (`quality-gates` spec): Python >=3.10,<3.12 only, because locked `blpapi`/`pandas`/`aiohttp` wheels exist only for CPython 3.10/3.11. Any target version must resolve and test on both 3.10 and 3.11.
- Target-version metadata (PyPI): aiohttp 3.14.5 requires Python >=3.10; Flask 3.1.3 requires Python >=3.9 and `werkzeug>=3.1.0`; Werkzeug 3.1.9 requires Python >=3.9; filelock 4.2.1 through 4.6.1 all require Python >=3.11, and 4.1.0 is the last release permitting Python 3.10.
- Used API surface is narrow: Flask (`Flask`, `Response`, `jsonify`, `request`, `@app.route`) in `app.py`, with route tests via `test_client`; aiohttp (`ClientSession`, `session.get`, `raise_for_status`, `response.json`) in `stock_info_1.py`, with no live-network test.

## Goals / Non-Goals

**Goals:**

- Zero open high Dependabot alerts against aiohttp, Flask, and Werkzeug at versions locked in `uv.lock`, on both Python 3.10 and 3.11.
- Raise the `quality-gates` bar from critical-only to critical-or-high for runtime dependencies, with the runtime/dev boundary stated explicitly.

**Non-Goals:**

- No application code, route, or API changes.
- No medium/low remediation beyond what the three upgrades incidentally close (requests, python-dotenv mediums stay).
- No disposition of the filelock py<3.11 alert in this change (see Open Questions).

## Decisions

### 1. Upgrade all three packages in one change, to latest 3.x

Pin the latest available aiohttp 3.14.x (minimum 3.14.4), Flask 3.1.x, and Werkzeug 3.1.x at apply time, subject to the lock-diff and gate checks in tasks.md. Latest patch releases are the upstream-tested coherent Flask/Werkzeug pairing and avoid re-opening this change when the next advisory lands against the minimum patched version.

Alternatives considered:

- Minimum patched pins (aiohttp 3.14.4, Flask 2.2.5, Werkzeug 2.2.3): rejected. Werkzeug 2.2.3 leaves GHSA-2g68-c3qc-8985 (debugger RCE, patched only in 3.0.3) open, so the high tier does not close.
- Per-package split changes, following the `remediate-critical-waitress-alerts` precedent: rejected here. The raised gate requires zero high runtime alerts on `main`; splitting would leave the gate red between changes or force the spec change into the last split.

Fallback: if the latest 3.x fails the quality gate, drop to the minimum coherent patched set (aiohttp 3.14.4; Flask 3.0.x with Werkzeug 3.0.3+), re-verify the pairing metadata at apply time, and record the fallback in the pull request description.

### 2. Flask and Werkzeug move as a coupled pair

Flask 3.1 declares `werkzeug>=3.1.0`; Werkzeug 3.x is the only line closing both Werkzeug high advisories. Upgrading either alone either breaks resolution or leaves a high alert open. The exact-pin style in `Bloomberg_API/pyproject.toml` is preserved for both (Werkzeug stays explicitly pinned as today, rather than relying on Flask's transitive requirement).

Alternative considered: unpin Werkzeug and let Flask's requirement float it. Rejected: it changes the file's established style, and Dependabot tracks the transitive entry separately anyway.

### 3. Upgrade aiohttp despite client-only reachability

Most aiohttp high advisories are server-side (WebSocket, multipart server parsing, `add_domain` routing), while this codebase uses aiohttp only as a client. Upgrade anyway: advisories against the client response parser are reachable from upstream responses, the pin is direct runtime cost of one line, and dismissing 15 advisories as unused costs more review than the upgrade. The narrow client surface (`ClientSession`/`get`/`json`) is stable from 3.8 to 3.14.

### 4. Exclude filelock by defining "runtime dependency" in the spec

Filelock 4.1.0 enters the lockfile only on the Python <3.11 branch, transitively via `virtualenv` (dev group, through pre-commit) and `python-discovery`. Production installs run `uv sync --locked --no-dev`, which excludes it. No patched filelock (4.2.1+) supports Python 3.10.

Alternatives considered:

- Drop Python 3.10 support to unlock filelock 4.3.0+: rejected for this change. It reverses a documented `quality-gates` constraint rooted in `blpapi`/`pandas` wheel availability and is a migration of its own, disproportionate to a dev-only transitive alert.
- Force filelock >=4.3.0 via a workspace override: impossible on 3.10; resolution would fail or silently drop the 3.10 environment.
- Dismiss the alert in the GitHub UI: recorded as a possible follow-up, not done here; the spec exclusion must stand on the runtime definition, not on a UI state.

### 5. Lock-diff inspection bounds the blast radius

Regeneration is expected to move only aiohttp, Flask, Werkzeug, and their dependencies (aiohttp: yarl, multidict, propcache, frozenlist, aiosignal, attrs, aiohappyeyeballs, async-timeout; Flask: blinker, itsdangerous, Jinja2, click, MarkupSafe). `blpapi`, `pandas`, `numpy`, and every unrelated pin must not move. Any unrelated movement stops the change for investigation, mirroring the waitress precedent.

## Risks / Trade-offs

- Flask 3 breaking change outside the tested surface (sessions, error handlers) → route tests (`test_client`) plus Docker smoke test on the production `serve()` path; rollback is a pin/lock revert.
- aiohttp client fetch path (`fetch_data` against api.fireant.vn) has no live test → typecheck, import tests, and existing `stock_info_1` unit tests cover signatures; residual risk accepted and called out in the PR. The used call surface is unchanged.
- New transitive dependency (aiohappyeyeballs, propcache) lacks Python 3.10 wheels → `uv lock`/sync on 3.10 fails loudly in CI; fallback per Decision 1.
- Dependabot alert closure lags a merge (rescan timing) → primary evidence is locked version >= first patched version; alert re-query is confirmatory and may need a wait before it reads zero.
- Raising the gate to high means future high advisories block merges until patched → intentional; medium/low remain non-blocking, matching the project's alert volume (96 medium / 63 low would make a medium bar unworkable today).

## Migration Plan

Single pull request: three pin lines in `Bloomberg_API/pyproject.toml` plus regenerated `uv.lock`, with the spec delta synced before archive per repository workflow. No data, API, or deployment migration. Rollback: revert the pull request; pins and lock return to the prior versions atomically. `Handle_BB_API` (pandas, requests only) is unaffected.

## Open Questions

- Filelock py<3.11 disposition (dismiss with reason, or drop Python 3.10 in a dedicated change): deferrable, does not affect this change's specs, approach, or tasks. Track as a follow-up after this change lands.
