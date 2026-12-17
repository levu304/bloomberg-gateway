# Proposal

## Why

Bloomberg enforces a **daily hit quota per terminal user** (security/field pairings; exact cap visible only via `WAPI<GO>` on the terminal). The gateway shares the seat with human terminal users, so human Excel/API usage burns the same quota invisibly.

Today quota exhaustion is **silent and wasteful**:

- A `responseError` with category `LIMIT` (e.g. `DAILY_LIMIT_REACHED`, per the BLPAPI Core Developer Guide) carries no `securityData`, so the refdata/bulk/historical parsers yield nothing and routes return **HTTP 200 `[]`** — indistinguishable from legitimately empty data. Category alone does not prove exhaustion: a 2026-12-17 terminal probe returned `LIMIT / WORKFLOW_REVIEW_NEEDED` (code `-4002`) on every refdata request — a non-exhaustion limit the classifier must distinguish by subcategory/code.
- Intraday handling only prints the error; the route still returns an empty result.
- Every subsequent request still leases a scarce session-pool slot, round-trips to Bloomberg, and fails again — until the daily reset.

Clients cannot tell quota exhaustion from empty data, cannot back off, and the gateway burns pool capacity retrying into a wall.

## What Changes

- **Detect upstream quota exhaustion on every Bloomberg path** (refdata, bulk, historical, BQL, field search, intraday/bar/tick, index variants): a `responseError` whose category is `LIMIT` with a daily-exhaustion subcategory/code (workflow-review-class limits excluded) surfaces as a distinct quota error instead of empty data or the generic connection error — including when delivered inside `REQUEST_FAILURE`/`REQUEST_STATUS` messages, not only RESPONSE payloads.
- **Daily circuit breaker**: the first quota error trips a breaker. While tripped, all routes hard-refuse with **HTTP 429** and a structured quota body, without leasing a session or sending a Bloomberg request. The breaker clears automatically at the next daily reset (process-local midnight).
- **Optional proactive daily budget**: an env-configured daily hit budget. When set, requests are admitted only if their estimated hit weight fits the remaining budget; when unset/invalid, admission counting is disabled and only the breaker protects the seat. Refdata weight = tickers × fields; historical = tickers × fields × estimated periods; bulk = tickers × fields (nominal); intraday, BQL, field search, and index-member requests carry weight 0 and rely on the breaker.
- **Runtime settings** resolved in `utils.py` following the existing pool-settings pattern (invalid values fall back safely), documented in `Bloomberg_API/.env.example` and README.
- **Tests** with the existing fake `blpapi`: LIMIT detection per path, breaker trip/refuse/reset, budget admission, 429 shape, and no-lease/no-send while refused.

Non-goals:

- Monthly unique-securities cap (deferred; daily-only).
- Persistence of counters/breaker across process restart (in-memory v1; breaker re-trips on the next upstream LIMIT).
- Multi-instance coordination (deployment is a single container/process on the terminal host).
- Raising entitlement or provisioning a dedicated API seat (ops/commercial decision).
- Queueing, delaying, or retrying refused requests — hard refuse only.
- Measuring human terminal usage — only observable via `WAPI<GO>`; the breaker is the backstop for that invisible burn.

## Capabilities

### New Capabilities

- `bloomberg-quota`: how the gateway detects upstream Bloomberg daily-quota exhaustion, trips a daily breaker, optionally admits requests against a configurable daily hit budget, and refuses requests with HTTP 429 until the daily reset.

### Modified Capabilities

- None. Existing capabilities (`session-lifecycle`, `request-input-validation`, `runtime-configuration`, timeout specs) keep their requirements; quota refusal happens before session lease and does not change lease semantics of admitted requests.

## Impact

- `Bloomberg_API/blp1.py`, `Bloomberg_API/process.py`: refdata/bulk/historical/BQL/field-search paths inspect `responseError`; LIMIT raises the distinct quota error instead of yielding empty results.
- `Bloomberg_API/async_handler.py`: intraday paths classify `responseError` category `LIMIT` instead of print-and-continue.
- `Bloomberg_API/app.py`: pre-lease quota gate returns HTTP 429 with structured body; breaker/counter state shared per process. Historical routes gain ticker/field/date validation before the gate (they had none), and forward `periodicitySelection` into the historical weight.
- `Bloomberg_API/utils.py`: resolve daily budget (and reset timezone basis) from config with safe fallbacks.
- New small module for quota state (counter + breaker), kept terminal-independent and unit-testable like `session_pool.py`.
- `Bloomberg_API/.env.example`, `README.md`: document new settings, defaults, and the WAPI procedure to size the budget.
- `tests/`: fake-`blpapi` cases for LIMIT responses; unit cases for breaker/counter/reset.
- No new dependencies. No wire-protocol change. No Bloomberg entitlement change.

## Assumptions

- Seat daily cap and human reserve are currently unknown. Budget therefore defaults to **unset = breaker-only**; ops sets it after reading `WAPI<GO>` (cap, used, reset time) over several days. No invented cap number ships in code.
- Daily reset boundary is process-local midnight under the container `TZ` (`Asia/Ho_Chi_Minh` in `docker-compose.yaml`); WAPI reset display must confirm this before ops relies on counter accuracy.
- Hit weights for bulk/intraday/BQL are not confidently knowable pre-request; they are breaker-covered, not counter-admitted, in v1.
- Deployment remains one container/one serving process attached to one terminal seat.
- The gateway sits on the trusted terminal-host network with no per-client authentication (pre-existing); quota/budget state is seat-wide, so any admitted client can exhaust it for all clients until the daily reset — accepted shared-fate exposure, same as the seat quota itself.
- Exact daily-exhaustion subcategory/codes per service are unknown until genuine terminal capture (task 5.1); workflow-review-class codes are provisionally excluded, and production breaker enablement is gated on that enumeration.
