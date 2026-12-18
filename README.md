# Bloomberg Gateway

## Development (uv workspace)

Dependencies live in `pyproject.toml` per workspace member (`Bloomberg_API`,
`Handle_BB_API`) with one shared `uv.lock` at the repo root. There is no
`requirements.txt` anymore.

Install the workspace environment from the repo root:

```
uv sync
```

Run the service:

```
cd Bloomberg_API && uv run python app.py
```

`ENV` is optional and defaults to `development` when unset; no env file is
required. See `Bloomberg_API/.env.example` for the recognized values.

Synchronous Bloomberg sessions are pooled per serving process (lazy,
exclusive leases, healthy reuse, deterministic stop on discard/shutdown):

- `BLOOMBERG_SYNC_POOL_SIZE` — positive integer slots, default `2`.
  Counts idle, leased, reserved, and quarantined slots (a session whose
  stop cannot be confirmed stays quarantined until process restart).
- `BLOOMBERG_SYNC_POOL_WAIT_SECONDS` — positive finite checkout wait,
  default `1`. Exhaustion returns the route's existing connection-error
  response without sending a Bloomberg request.

Missing or invalid values fall back to the corresponding default without
failing startup. The cap is per serving process, so multiply by process
count (and account for intraday fan-out) before tuning on a terminal.
Confirm defaults with authorized terminal measurements (cold/warm latency,
checkout saturation, simultaneous session headroom, native stop, orderly
shutdown) before production enablement. Rollback trigger: sustained pool
exhaustion, rising checkout timeouts, or quarantined slots after unconfirmed
stops — roll back by redeploying the prior version (pool size 1 serializes
work; it is not rollback).

Terminal measurements, 2026-12-17 (authorized LAN terminal, temporary
forwarding to its localhost-only API service; probe-only, not production
wiring): cold session start 0.08–0.40 s, first `refdata` open 0.62–0.88 s,
warm request 0.69 s (1.25 s including first open), concurrent pair
0.69/0.71 s, third checkout at pool size 2 failed after 1.01 s, four
simultaneous sessions started and opened service OK, native stop returned
true in ~0.001 s and restart of the same native session returned false
(fresh session required), orderly shutdown stopped the idle session,
rejected new leases, and stopped the active session on return with zero
quarantined slots. Defaults retained (`2` slots, `1` s wait); no deployment
override. Caveat: every reference-data request returned
`LIMIT / WORKFLOW_REVIEW_NEEDED (-4002)`, so warm figures are error-response
latency — re-measure successful-data latency after workflow approval before
enabling production data routes.

Add a dependency to a workspace member (this updates that member's
`pyproject.toml` and `uv.lock`):

```
uv add --package bloomberg-api <package>
```

`blpapi==3.26.11.1` is in the lock, sourced from Bloomberg's package index
via an explicit index in `Bloomberg_API/pyproject.toml`; `uv sync` (including
the Docker image build) installs it from `uv.lock`. Tests never import the
real package: `tests/conftest.py` injects a fake before any app import.

Supported Python: 3.10-3.11 (`requires-python = ">=3.10,<3.12"` in both member
`pyproject.toml` files; 3.11 verified locally and in the Docker image).
3.12+ needs a `.python-version` plus a re-lock (and pin bumps):
`pandas==1.5.3` and `aiohttp==3.8.4` have no wheels beyond 3.11, so
`uv sync` on 3.12/3.13 fails building them from sdist.

## Quality gates

Install the workspace environment (including the root dev dependency group)
from the repo root:

```
uv sync
```

Run the full local gate (ruff check, ruff format, strict mypy, pyscn,
pytest) — the same commands CI runs:

```
uv run pre-commit run --all-files
```

Or run each check individually:

```
uv run ruff check
uv run ruff format --check
uv run mypy Bloomberg_API Handle_BB_API tests
uv run pyscn check --select complexity,deadcode,deps Bloomberg_API Handle_BB_API tests
uv run pytest --cov
```

pyscn is pinned in the root dev dependency group (`pyscn==1.33.4`); its
thresholds and legacy baseline live in `[tool.pyscn]` in `pyproject.toml`.
The dependency carries a platform marker excluding macOS x86_64 (no PyPI
wheel exists for Intel Macs), so `uv sync` works there without pyscn.
On Intel Macs install the binary with `brew install pyscn` or
`go install github.com/ludo-technologies/pyscn/cmd/pyscn@v1.33.4`, run
`pyscn check` directly, and skip the hook with
`SKIP=pyscn uv run pre-commit run --all-files`.

Tests need no Bloomberg terminal: `tests/conftest.py` installs a fake
`blpapi` module and sets `ENV=test`. Coverage is measured only on the
terminal-independent surface (`app.py`, `utils.py`, `overrides.py`,
`Handle_BB_API/*`) with a 70% floor; see `[tool.coverage]` in the root
`pyproject.toml`.

## MCP facade

`Bloomberg_API/mcp_server.py` exposes the nine tier-1 tools
(`bloomberg_get_reference_data`, `bloomberg_get_historical_data`,
`bloomberg_get_bulk_data`, `bloomberg_get_intraday_bars`,
`bloomberg_get_intraday_ticks`, `bloomberg_run_bql`,
`bloomberg_search_fields`, `bloomberg_get_field_info`,
`bloomberg_get_universe`) over MCP, delegating to the same pooled
`ApiBB` layer as the Flask routes. It is a separate process with its
own session pool (same `BLOOMBERG_SYNC_POOL_*` settings), so each MCP
process adds its own pool slots (default 2) to the host terminal's
simultaneous sessions.

The server is remote-only: every startup serves streamable-http
(loopback by default, no transport-selection setting):

```
cd Bloomberg_API && uv run python mcp_server.py
```

This listens on `http://127.0.0.1:8080/mcp` unless `MCP_HOST` / `MCP_PORT`
say otherwise. Client configuration (HTTP URL; add the `headers` block
only when `MCP_API_KEY` is set):

```json
{
  "mcpServers": {
    "bloomberg-gateway": {
      "url": "http://127.0.0.1:8080/mcp",
      "headers": { "Authorization": "Bearer <MCP_API_KEY>" }
    }
  }
}
```

Settings (`MCP_HOST`, `MCP_PORT`, `MCP_API_KEY`, `MCP_MAX_ROWS`,
`MCP_MAX_CHARS`) and defaults are documented in
`Bloomberg_API/.env.example`. Binding HTTP to a non-loopback host
requires `MCP_API_KEY`; when a key is set, HTTP requests must carry
`Authorization: Bearer <key>`. Use a long random `MCP_API_KEY` (at
least 32 characters), and rate-limit repeated rejected authentication
attempts at the TLS-terminating proxy. Non-loopback deployment also requires a
TLS-terminating proxy in front of the server or a trusted private
network: the server itself speaks plaintext HTTP, so credentials and
data traverse it unencrypted. Tool results are structured JSON by
default (`response_format="markdown"` opts into a capped table with a
visible truncation notice); failures are structured tool errors
(validation / connection / upstream), never data rows. Intraday calls
cap live native sessions at two per MCP process (bar and ticks share the
bound); a native stop that cannot be confirmed quarantines that permit
until process restart (the call keeps its original result or error) —
restart the MCP server to recover quarantined intraday capacity.
Intraday tick timestamps are wall-clock times in `tz` (default
`Asia/Ho_Chi_Minh`); ambiguous or nonexistent times reject naming the
timestamp parameter. Tick `adjust` is unsupported and rejects naming
`adjust` (bars honor it). Reference and bulk override values must be
strings, booleans, integers, or finite floats.
