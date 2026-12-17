# Design

## Context

See proposal.md for motivation. Current-state facts that shape this design:

- Flask routes in `Bloomberg_API/app.py` validate input first (`overrides.py`, HTTP 400), then lease one of 2 pooled sessions (`session_pool.py`, 1s checkout wait), then call `ApiBB` (`blp1.py`). Pool exhaustion and Bloomberg failures surface as `ConnectionError`, returned as HTTP 200 strings on most routes.
- Request paths consume events three different ways: `process.py:rec_events` + `process_ref` (refdata/bulk), guarded consumers in `blp1.py` (historical, BQL, field search), and `async_handler.py` handlers (intraday bar/tick). A `LIMIT` `responseError` contains no data element, so all three paths currently degrade to empty results or generic errors.
- Serving is a single waitress process (`threads=27`) in one container on the Bloomberg terminal host (`TZ=Asia/Ho_Chi_Minh`). Quota state can therefore live in one process, in memory, next to `SessionPool`.
- No auth or client identity exists; quota is seat-wide, not per-client.

Diagram assumptions (recorded, not user-confirmed): purpose = design inside existing code; format = ASCII; rigor = lightweight C4-inspired (container + component only).

```text
CONTAINER LEVEL
+---------------------------+        +------------------------------+
| Clients (internal)        |        | Bloomberg terminal host      |
+-------------+-------------+        |  Terminal seat (quota owner) |
              | HTTP                 |  Humans (Excel/API) share    |
              v                      |  same seat quota - invisible |
+---------------------------+        +---------------^--------------+
| Gateway container         |   BLPAPI        |                      |
|  Flask routes + guard     +---------------+  Desktop API session   |
|  SessionPool (2 slots)    |                +----------------------+
|  ApiBB / handlers         |
+---------------------------+
        QuotaGuard sits in gateway process, beside SessionPool.
        WAPI<GO> on terminal is the only source of true cap/usage.
```

```text
COMPONENT LEVEL (one serving process)
route handler
  |
  | 1. validate input (existing, HTTP 400 wins over quota refusal)
  | 2. QuotaGuard.admit(weight) --tripped/over-budget--> HTTP 429, no lease
  v
SessionPool.acquire() -> ApiBB method -> Bloomberg
  |
  | responseError category == LIMIT (classifier at each consumer)
  v
raise QuotaExceededError -> route catches BEFORE ConnectionError
  |
  +--> QuotaGuard.trip()  (breaker on until next local midnight)
  +--> HTTP 429 structured body + Retry-After
```

## Goals / Non-Goals

**Goals:**

- No silent `200 []` on quota exhaustion, on any path.
- After the first upstream `LIMIT`, zero further Bloomberg sends until daily reset; refusal costs no pool slot.
- Optional budget admission with honest per-route weights and a safe off-by-default setting.
- Classifier and guard unit-testable without a terminal, matching `session_pool.py` / fake-`blpapi` test style.

**Non-Goals:**

- Monthly unique-securities tracking, persistence across restart, multi-process coordination (see proposal).
- Queueing/retry/backoff behavior for refused clients.
- Measuring or budgeting human seat usage from inside the gateway.

## Decisions

### D1. Detect LIMIT at each event consumer; raise a distinct error

Add one classifier for the parsed `responseError` (category equals `LIMIT`) and invoke it where each path already inspects messages: `process_ref`/`rec_events` consumers (refdata, bulk and index variants routed through them), the guarded consumers in `blp1.py` (historical, BQL, field search), and `async_handler.py` RESPONSE handlers (intraday). On LIMIT, raise `QuotaExceededError` (subclass of `ConnectionError` so existing `except` clauses and session-invalidation semantics still hold; routes catch it before the generic handler).

Alternatives considered:

- Detect empty results in `app.py` — rejected: `[]` is also legitimate empty data; ambiguous.
- Detect only in the guarded receive loop (`_consume_bounded_events`) — rejected: refdata/bulk/intraday do not all pass through it.

Session handling on LIMIT: keep existing abnormal-completion semantics (session marked invalidated/discarded). The session is almost certainly healthy, but discarding once is safe and consistent with `session-lifecycle`; after the trip, no further leases are spent that day anyway.

### D2. Breaker and counter in a new `quota_guard.py`, lazy daily rollover

New terminal-independent module beside `session_pool.py`: thread-safe (`threading.Lock`, waitress serves 27 threads) `QuotaGuard` holding `tripped_on: date | None`, `consumed: int`, `budget: int | None`. No timers or background threads: every `admit()` first rolls state over when the process-local date has advanced past the stored date (breaker clears, consumed resets to 0). Trip-once semantics: `trip()` records today's date; admission refused while `tripped_on == today`.

Alternatives considered:

- Background reset thread — rejected: lazy rollover on access is simpler and cannot drift from the admission path.
- File/SQLite persistence — rejected for v1: container filesystem does not survive recreate anyway; in-memory reset is spec'd and the breaker re-trips on the next upstream LIMIT. Revisit only if restarts turn out frequent.

### D3. Route-level gate after validation, before lease

Each route: existing validation first (400 precedence unchanged, and weights computed from validated lists), then `guard.admit(weight)`; refusal returns 429 without touching the pool. `QuotaExceededError` caught per route: `guard.trip()` then same 429 response. A shared helper in `app.py` keeps the 16 routes consistent.

429 body (observable contract, per spec): `{"error": "bloomberg_daily_quota_exceeded", "reset_at": "<next local midnight, ISO 8601>"}` plus a `Retry-After` header in seconds until reset.

### D4. Weights: exact where Bloomberg's formula is known, zero where opaque

| Path | Weight | Basis |
|---|---|---|
| Refdata `/getField`, `/getIndexField` | tickers × fields | Bloomberg hit = security/field pairing; duplicates count |
| Historical `/getHistorical`, `/getIndexHistorical` | tickers × fields × estimated periods | periods estimated from range + periodicity, rounded up, bounded by existing 30-day validation cap |
| Bulk `/getBulk`, `/getIndexBulk` | tickers × fields (nominal) | BDS expansion unknown; nominal weight + breaker backstop |
| Intraday bar/tick/vwap, BQL | 0 | tick/query expansion unknowable pre-request; breaker-covered |
| Field search, index members | 0 | search/structure, not data pulls; breaker-covered |

Weights live in route-adjacent helpers in `app.py` (or `quota_guard.py` pure functions), unit-tested directly.

### D5. Budget env, off by default, pool-settings fallback style

`BLOOMBERG_DAILY_HIT_BUDGET`: positive integer enables counting; unset/empty/invalid/non-positive resolves to `None` (breaker-only), resolved in `utils.py` mirroring `resolve_pool_settings`. No numeric default ships: the seat cap is unknown until ops reads `WAPI<GO>`, and an invented default could either brick the gateway or protect nothing.

Kill-switch `BLOOMBERG_QUOTA_GUARD_ENABLED` (default on): `off` bypasses admission, tripping, and 429 mapping, restoring legacy behavior as an operational escape hatch for a classifier false-positive. Rollback otherwise = redeploy previous image.

### D6. Shared-seat safety rests on the breaker, not the counter

Because human usage is invisible, the counter is a lower bound and the budget is an ops policy (cap minus human reserve, sized from WAPI snapshots). The breaker is the correctness mechanism: it bounds overshoot to at most one refused-after-trip request per seat exhaustion, regardless of who burned the quota.

## Risks / Trade-offs

- [Real `LIMIT` payload shape varies by service] → Tolerant classifier (parsed category primary); pre-apply verification task captures a genuine payload via a raw BLPAPI probe on the terminal host when the seat next exhausts naturally. Do not deliberately burn quota to manufacture one.
- [Historical/bulk weights underestimate true hits] → Budget is approximate by design; breaker backstop bounds damage; weights are config-adjacent constants, tunable without protocol change.
- [Reset boundary TZ mismatch (container vs terminal)] → Lazy rollover uses process-local date; verify against WAPI reset display before enabling a budget (open question below). Worst case: breaker clears hours early/late for one day.
- [False-positive trip bricks gateway until midnight] → Kill-switch env (D5) + restart clears in-memory state (spec'd); classifier limited to explicit category `LIMIT`.
- [Future multi-process deployment silently splits budget] → Documented single-process constraint in README/env example; guard state is per-process by design.
- [Quota raise discards a healthy pooled session] → One discarded session on trip day only; consistent with existing abnormal-completion specs.

## Migration Plan

1. Ship with guard enabled, budget unset: behavior identical on success paths; only LIMIT outcomes change (429 + breaker).
2. Terminal-host verification (tasks): raw probe shapes, WAPI cap/reset capture.
3. Ops collects WAPI daily snapshots 5–10 days; derives human reserve; sets `BLOOMBERG_DAILY_HIT_BUDGET`.
4. Rollback: set `BLOOMBERG_QUOTA_GUARD_ENABLED=off` (instant, no redeploy) or redeploy previous image. In-memory state loss on rollback is harmless.

## Open Questions

- Exact `responseError` dict shape per service on `LIMIT` (category key path/value casing) — answerable on terminal host, no spec impact if classifier stays tolerant.
- Terminal-host daily reset timezone vs container `TZ=Asia/Ho_Chi_Minh` — affects only counter accuracy, not breaker correctness beyond one boundary.
- True historical hit formula (per returned date row vs per field/date cell) — affects weight constants only.
