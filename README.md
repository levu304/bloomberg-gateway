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

Daily quota guard: Bloomberg enforces a daily hit quota per terminal seat,
shared with human terminal users. When any path (refdata, bulk, historical,
BQL, field search, intraday bar/tick, index variants) receives a
`responseError` with category `LIMIT` identifying daily hit-quota
exhaustion — in a RESPONSE/PARTIAL_RESPONSE payload or delivered inside a
`REQUEST_FAILURE`/`REQUEST_STATUS` message — the gateway trips a
per-process breaker and answers that request — and every subsequent
request until the next process-local midnight (`TZ`) — with HTTP 429
`{"error": "bloomberg_daily_quota_exceeded", "reset_at": <next local
midnight ISO>}` plus a `Retry-After` header in seconds. Refusals happen
after input validation and before any session-pool lease, so a refused
request sends nothing to Bloomberg. Category `LIMIT` alone is not proof
of exhaustion: non-exhaustion limits such as `WORKFLOW_REVIEW_NEEDED`
(code `-4002`) are provisionally excluded from the classifier — an
exclusion set to be replaced by the enumerated daily-exhaustion codes
from the terminal-host capture (below). Other `responseError` handling
is unchanged, and a malformed error payload whose elements cannot be
read is logged and treated as non-quota. Historical routes validate
tickers, fields, and date parseability before admission (HTTP 400,
no budget consumed, never masked by a 429).

- `BLOOMBERG_DAILY_HIT_BUDGET` — positive integer daily hit budget.
  Admitted requests consume estimated weight: refdata/index-field and
  bulk `tickers × fields` (bulk nominal), historical `tickers × fields ×
  estimated periods` (range and the `periodicitySelection` route
  parameter, forwarded downstream, defaulting to daily; rounded up);
  intraday, BQL, field search, index members, vwap, and stock info weigh
  `0`. A request over the remaining budget gets the same 429 without
  consuming budget. Unset, empty, invalid, or non-positive values disable
  counting (breaker-only mode) and never fail startup. No numeric
  default ships: the seat cap is unknown until measured (below).
- `BLOOMBERG_QUOTA_GUARD_ENABLED=off` — kill switch restoring full
  legacy LIMIT handling: no quota raise at the consumers, no admission
  or tripping, no 429 mapping, no pooled-session invalidation for a
  `LIMIT` response alone, and intraday keeps its per-ticker skip
  (successful tickers' data still returned). Use it for a classifier
  false positive; otherwise roll back by redeploying the prior image.
  Restarting the process also clears breaker and counters (the breaker
  re-trips on the next upstream daily-exhaustion `LIMIT`).

State is in-memory per serving process and resets on restart, so the
deployment must stay a single container/process on the terminal host;
multiple processes would each spend against their own unseen share of
the seat budget. The breaker (not the counter) is the backstop for
invisible human usage: it bounds overshoot to the first refused request
after the seat exhausts, whoever burned the quota. The gateway sits on
the trusted terminal-host network with no per-client authentication
(pre-existing): quota and budget state are seat-wide, so any admitted
client can exhaust them for all clients until the daily reset — the
same shared-fate exposure as the seat quota itself.

Sizing the budget from `WAPI<GO>` on the terminal (ops follow-up): record
the daily cap, used hits, and the reset timezone; confirm the reset
boundary against the container `TZ` midnight assumption; snapshot used
hits daily for 5–10 days; derive the human reserve (typical human daily
usage plus headroom); then set `BLOOMBERG_DAILY_HIT_BUDGET = cap −
reserve`. Sanity-check historical weight estimates against observed
daily hit deltas for known requests and adjust if they diverge. Until
this is done, ship breaker-only (budget unset).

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
