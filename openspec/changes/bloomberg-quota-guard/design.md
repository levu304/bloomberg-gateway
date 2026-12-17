# Design

## Context

See proposal.md for motivation. Current-state facts that shape this design:

- Flask routes in `Bloomberg_API/app.py` validate input first (`overrides.py`, HTTP 400), then lease one of 2 pooled sessions (`session_pool.py`, 1s checkout wait), then call `ApiBB` (`blp1.py`). Pool exhaustion and Bloomberg failures surface as `ConnectionError`, returned as HTTP 200 strings on most routes. Historical/index-historical routes are the exception: they validate nothing beyond presence of indices (no ticker/field/date validation) — D3 closes that gap before quota admission.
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
  | responseError category LIMIT + daily-exhaustion subcategory/code (D1 classifier at each consumer, incl. REQUEST_FAILURE delivery)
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

### D1. Detect daily-exhaustion LIMIT at each event consumer; raise a distinct error

Add one classifier for the parsed `responseError` and invoke it where each path already inspects messages: `process_ref`/`rec_events` consumers (refdata, bulk and index variants routed through them), the guarded consumers in `blp1.py` (historical, BQL, field search), and `async_handler.py` RESPONSE handlers (intraday). On a daily-exhaustion LIMIT, raise `QuotaExceededError` (subclass of `ConnectionError` so existing `except` clauses and session-invalidation semantics still hold; routes catch it before the generic handler).

Classifier definition (revised after PR #76 review): category `LIMIT` **and** subcategory/code identifying daily hit-quota exhaustion. Category alone is insufficient — the 2026-12-17 terminal probe returned `LIMIT / WORKFLOW_REVIEW_NEEDED` (code `-4002`) on every refdata request, which is not seat exhaustion and must not trip the breaker. The exact exhaustion codes/subcategories per service are enumerated from the genuine-payload capture (task 5.1); until enumerated, workflow-review-class codes are provisionally excluded and production enablement of the breaker is gated on that capture. Dict inspection is key-order independent (a non-LIMIT `category` key never masks a nested `responseError`); element-access failures are logged and treated as non-quota.

Delivery forms: classify failure-status messages too, not only RESPONSE/PARTIAL_RESPONSE payloads — `_consume_bounded_events` REQUEST_STATUS branch, the `field_search` REQUEST_STATUS loop, the `rec_events` failure branch, and non-RESPONSE events in the intraday handlers. A genuine LIMIT delivered as `REQUEST_FAILURE` must trip the breaker instead of degrading to the generic abort/empty result (this failure-status gap is the same bug class fixed by the bounded-loop series #46/#52/#56).

Alternatives considered:

- Detect empty results in `app.py` — rejected: `[]` is also legitimate empty data; ambiguous.
- Detect only in the guarded receive loop (`_consume_bounded_events`) — rejected: refdata/bulk/intraday do not all pass through it.
- Category-only match (original D1) — rejected after review: observed `WORKFLOW_REVIEW_NEEDED` limits false-trip the breaker for a full day.

Session handling on LIMIT (guard enabled): keep existing abnormal-completion semantics (session marked invalidated/discarded). The session is almost certainly healthy, but discarding once is safe and consistent with `session-lifecycle`; after the trip, no further leases are spent that day anyway. With the guard disabled (D5), LIMIT alone must not invalidate the session — legacy handling resumes untouched.

### D2. Breaker and counter in a new `quota_guard.py`, lazy daily rollover

New terminal-independent module beside `session_pool.py`: thread-safe (`threading.Lock`, waitress serves 27 threads) `QuotaGuard` holding `tripped_on: date | None`, `consumed: int`, `budget: int | None`. No timers or background threads: every `admit()` first rolls state over when the process-local date has advanced past the stored date (breaker clears, consumed resets to 0). Trip-once semantics: `trip()` records today's date; admission refused while `tripped_on == today`. The constructor rejects a budget that is neither `None` nor positive (the settings path in D5 never passes one; direct construction must not create a permanently-refusing guard). `reset_at` and `Retry-After` are computed from a single clock read so the 429 body and header can never straddle midnight inconsistently.

Alternatives considered:

- Background reset thread — rejected: lazy rollover on access is simpler and cannot drift from the admission path.
- File/SQLite persistence — rejected for v1: container filesystem does not survive recreate anyway; in-memory reset is spec'd and the breaker re-trips on the next upstream LIMIT. Revisit only if restarts turn out frequent.

### D3. Route-level gate after validation, before lease

Each route: existing validation first (400 precedence unchanged, and weights computed from validated lists), then `guard.admit(weight)`; refusal returns 429 without touching the pool. `QuotaExceededError` caught per route: `guard.trip()` then same 429 response. A shared helper in `app.py` keeps the 16 routes consistent.

Historical routes gap (found in review): `/getHistorical` and `/getIndexHistorical` ran no validation, so admission consumed budget for requests that then failed locally on unparseable dates, and a tripped breaker masked malformed input with 429 instead of 400. Remediation: these routes gain the same validators as other weighted routes (`validate_tickers`/`validate_fields` plus date-parseability checks on `start_date`/`end_date`) before `admit()`; malformed input returns the validation error and consumes nothing. Historical routes also accept and forward `periodicitySelection` (to both the downstream request kwargs and `historical_weight`), so the estimated-periods periodicity input is reachable instead of dead.

429 body (observable contract, per spec): `{"error": "bloomberg_daily_quota_exceeded", "reset_at": "<next local midnight, ISO 8601>"}` plus a `Retry-After` header in seconds until reset.

### D4. Weights: exact where Bloomberg's formula is known, zero where opaque

| Path | Weight | Basis |
|---|---|---|
| Refdata `/getField`, `/getIndexField` | tickers × fields | Bloomberg hit = security/field pairing; duplicates count |
| Historical `/getHistorical`, `/getIndexHistorical` | tickers × fields × estimated periods | periods estimated from validated range + `periodicitySelection` route parameter (default daily), rounded up |
| Bulk `/getBulk`, `/getIndexBulk` | tickers × fields (nominal) | BDS expansion unknown; nominal weight + breaker backstop |
| Intraday bar/tick/vwap, BQL | 0 | tick/query expansion unknowable pre-request; breaker-covered |
| Field search, index members | 0 | search/structure, not data pulls; breaker-covered |

Weights live in route-adjacent helpers in `app.py` (or `quota_guard.py` pure functions), unit-tested directly.

### D5. Budget env, off by default, pool-settings fallback style

`BLOOMBERG_DAILY_HIT_BUDGET`: positive integer enables counting; unset/empty/invalid/non-positive resolves to `None` (breaker-only), resolved in `utils.py` mirroring `resolve_pool_settings`. No numeric default ships: the seat cap is unknown until ops reads `WAPI<GO>`, and an invented default could either brick the gateway or protect nothing.

Kill-switch `BLOOMBERG_QUOTA_GUARD_ENABLED` (default on): `off` bypasses admission, tripping, and 429 mapping, and restores legacy LIMIT handling exactly — the detection raise is gated on the guard being enabled (in `blp1.py` consumers and `async_handler.py`), a LIMIT alone does not invalidate the pooled session, and intraday keeps the legacy per-ticker skip (partial results returned). This is the operational escape hatch for a classifier false-positive; the previous implementation raised regardless, so `off` still discarded sessions and aborted whole intraday requests. Rollback otherwise = redeploy previous image.

### D6. Shared-seat safety rests on the breaker, not the counter

Because human usage is invisible, the counter is a lower bound and the budget is an ops policy (cap minus human reserve, sized from WAPI snapshots). The breaker is the correctness mechanism: it bounds overshoot to at most one refused-after-trip request per seat exhaustion, regardless of who burned the quota.

## Risks / Trade-offs

- [Real `LIMIT` payload shape varies by service] → Tolerant classifier (D1); pre-apply verification task captures a genuine payload via a raw BLPAPI probe on the terminal host when the seat next exhausts naturally. Do not deliberately burn quota to manufacture one. Capture must record subcategory/code per service and per delivery form (RESPONSE vs REQUEST_FAILURE), not only the category key path.
- [Non-exhaustion LIMIT categories false-trip the breaker] → Observed `LIMIT / WORKFLOW_REVIEW_NEEDED (-4002)` on the terminal (2026-12-17 probe). D1 requires an exhaustion subcategory/code; workflow-review-class codes provisionally excluded; production breaker enablement gated on the task 5.1 enumeration. Kill-switch (D5, now full legacy) + restart remain the escape hatches.
- [Historical/bulk weights underestimate true hits] → Budget is approximate by design; breaker backstop bounds damage; weights are config-adjacent constants, tunable without protocol change.
- [Reset boundary TZ mismatch (container vs terminal)] → Lazy rollover uses process-local date; verify against WAPI reset display before enabling a budget (open question below). Worst case: breaker clears hours early/late for one day.
- [Unauthenticated client burns shared budget / trips breaker] → Accepted v1 exposure: gateway is deployed on the trusted terminal-host network with no per-client identity (see proposal assumptions). Quota state is seat-wide by design; one client exhausting it denies all clients until reset — same shared-fate property the seat quota itself has.
- [Future multi-process deployment silently splits budget] → Documented single-process constraint in README/env example; guard state is per-process by design.
- [Quota raise discards a healthy pooled session] → One discarded session on trip day only; consistent with existing abnormal-completion specs.

## Migration Plan

1. Ship with guard enabled, budget unset: behavior identical on success paths; only refined daily-exhaustion LIMIT outcomes change (429 + breaker). Production enablement is gated on step 2's code enumeration (D1) — until then the observed workflow-review limits must not trip.
2. Terminal-host verification (tasks): raw probe shapes incl. subcategory/code and delivery form per service, WAPI cap/reset capture; enumerate daily-exhaustion codes into the classifier.
3. Ops collects WAPI daily snapshots 5–10 days; derives human reserve; sets `BLOOMBERG_DAILY_HIT_BUDGET`.
4. Rollback: set `BLOOMBERG_QUOTA_GUARD_ENABLED=off` (instant, no redeploy) or redeploy previous image. In-memory state loss on rollback is harmless.

## Open Questions

- Exact `responseError` dict shape per service on `LIMIT` (category key path/value casing) — answerable on terminal host, no spec impact if classifier stays tolerant.
- Enumerated daily-exhaustion subcategory/codes per service, and the full non-exhaustion `LIMIT` set (workflow-review class) to exclude — blocks production breaker enablement (D1, migration step 1); answerable only from genuine terminal captures (task 5.1).
- Whether historical routes should also inherit the intraday 30-day window cap — D3 adds parseability/ticker/field validation now; a range cap is a separate input-validation decision.
- Terminal-host daily reset timezone vs container `TZ=Asia/Ho_Chi_Minh` — affects only counter accuracy, not breaker correctness beyond one boundary.
- True historical hit formula (per returned date row vs per field/date cell) — affects weight constants only.
