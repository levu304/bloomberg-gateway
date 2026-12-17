# Tasks

## 1. Quota guard state and settings

- [x] 1.1 Add `Bloomberg_API/quota_guard.py`: thread-safe `QuotaGuard` with lazy process-local daily rollover (breaker clears and consumed hits reset when the local date advances), `admit(weight) -> bool`, `trip()`, `remaining()`, and next-midnight/`Retry-After` computation; pure functions for route weights (refdata/index-field tickers × fields, historical tickers × fields × estimated periods rounded up, bulk tickers × fields nominal, all other routes 0)
- [x] 1.2 Add `resolve_quota_settings(config)` to `Bloomberg_API/utils.py` mirroring `resolve_pool_settings`: `BLOOMBERG_DAILY_HIT_BUDGET` positive int else `None` (breaker-only), `BLOOMBERG_QUOTA_GUARD_ENABLED=off` disables the guard; invalid values never raise
- [x] 1.3 Unit tests (no terminal): admission consumes weight and refuses over-budget without consuming, disabled budget admits everything with breaker clear, trip refuses all weights, rollover clears breaker and counter, invalid settings fall back, concurrent admits never overshoot budget

## 2. Upstream LIMIT detection

- [x] 2.1 Add `QuotaExceededError(ConnectionError)` and a single `responseError` classifier (category `LIMIT` + daily-exhaustion subcategory/code; workflow-review-class codes excluded) shared by all consumers in `Bloomberg_API/blp1.py` and `Bloomberg_API/process.py`
- [x] 2.2 Hook classifier into refdata/bulk/index paths consuming via `rec_events`/`process_ref` so a LIMIT response raises `QuotaExceededError` instead of yielding empty results; preserve existing abnormal-completion session discard semantics
- [x] 2.3 Hook classifier into guarded consumers in `blp1.py` (historical, index historical, BQL, field search), including `REQUEST_FAILURE`/`REQUEST_STATUS` delivery paths
- [x] 2.4 Hook classifier into `Bloomberg_API/async_handler.py` bar/tick RESPONSE handling: record LIMIT and raise `QuotaExceededError` from the fetch instead of print-and-continue empty success
- [x] 2.5 Fake-`blpapi` tests per path: daily-exhaustion `responseError` raises quota error (not empty success, not generic message) in RESPONSE and `REQUEST_FAILURE` delivery; non-exhaustion `responseError` (incl. `WORKFLOW_REVIEW_NEEDED`) behavior unchanged

## 3. Route integration (HTTP 429 hard refuse)

- [x] 3.1 In `Bloomberg_API/app.py`, construct the shared `QuotaGuard` from resolved settings next to `session_pool`; add one helper returning the 429 response (`{"error": "bloomberg_daily_quota_exceeded", "reset_at": <next local midnight ISO>}` + `Retry-After` header)
- [x] 3.2 Per route, after validation and before `session_pool.acquire()`: compute weight, call `admit(weight)`, return 429 helper on refusal; catch `QuotaExceededError` before `ConnectionError`, call `guard.trip()`, return the same 429. Historical routes first gain ticker/field/date validation (none existed) so malformed input returns 400 and consumes no budget
- [x] 3.3 Apply to all routes, including weight-0 paths (intraday, BQL, field search, index members, vwap, stock info, getInfo): breaker refusal still applies when budget counting is disabled
- [x] 3.4 Route tests: 429 body/headers exact shape, refused request leases no pool slot and sends nothing (fake pool/session counters), tripping request itself returns 429, validation 400 still precedes quota refusal on every weighted route incl. historical, guard-disabled mode restores full legacy behavior (refdata + intraday), tripped refusal parametrized over all 16 routes

## 4. Documentation and configuration

- [x] 4.1 Document `BLOOMBERG_DAILY_HIT_BUDGET` (unset = breaker-only) and `BLOOMBERG_QUOTA_GUARD_ENABLED` in `Bloomberg_API/.env.example`
- [x] 4.2 Update `README.md`: quota behavior, per-process in-memory state and single-process constraint, kill-switch rollback, and the `WAPI<GO>` procedure (record cap/used/reset, snapshot daily for 5–10 days, derive human reserve, set budget = cap − reserve)

## 5. Terminal-host verification (ops follow-ups, breaker-only ships first)

- [ ] 5.1 On the terminal host, capture a genuine LIMIT `responseError` payload with a raw BLPAPI probe at the next natural seat exhaustion (do not manufacture one by burning quota); confirm classifier key path/casing per service and adjust if needed. Capture MUST record subcategory/code per service and per delivery form (RESPONSE vs `REQUEST_FAILURE`), enumerate the daily-exhaustion codes, and confirm workflow-review-class codes (`WORKFLOW_REVIEW_NEEDED`) are excluded. Production breaker enablement is gated on this enumeration (design D1)
- [ ] 5.2 Record `WAPI<GO>` daily cap, reset timezone vs container `TZ`, and daily used totals; confirm reset boundary matches process-local midnight assumption
- [ ] 5.3 After 5–10 days of snapshots, set `BLOOMBERG_DAILY_HIT_BUDGET` from derived human reserve; sanity-check historical weight estimates against observed daily hit deltas for known requests

## 6. PR #76 review remediation

- [x] 6.1 Classifier refinement in `quota_guard.py`: match category `LIMIT` + daily-exhaustion subcategory/code (workflow-review-class excluded provisionally, enumerated by 5.1); dict inspection independent of key order (a non-LIMIT `category` never masks a nested `responseError`); element-access failures logged, treated non-quota. Unit tests: `WORKFLOW_REVIEW_NEEDED` → no trip, mixed-order dict → trip, broken element → logged miss
- [x] 6.2 Classify `REQUEST_FAILURE`/`REQUEST_STATUS` delivery: `_consume_bounded_events` (historical/BQL), `field_search` REQUEST_STATUS loop, `rec_events` failure branch (`process.py`), non-RESPONSE events in `async_handler.py` handlers. Scripted fake-`blpapi` tests per delivery form asserting quota raise + session invalidation
- [x] 6.3 Historical validation before admission: `validate_tickers`/`validate_fields` + date-parseability on `/getHistorical` and `/getIndexHistorical` before `admit()`; forward `periodicitySelection` route parameter to downstream kwargs and `historical_weight`. Route tests: malformed historical input → 400, budget unchanged, no 429 masking even while tripped
- [x] 6.4 Kill-switch = full legacy: gate the LIMIT raise on guard-enabled in `blp1.py` consumers and `async_handler.py`; when disabled, LIMIT alone invalidates no pooled session and intraday keeps per-ticker skip with partial results. Tests: disabled refdata LIMIT → legacy result + session kept; disabled intraday mixed LIMIT/success → partial data, breaker clear
- [x] 6.5 `QuotaGuard` hardening: constructor rejects budget neither `None` nor positive; `reset_at`/`Retry-After` from a single clock read (pair helper); dedupe `bulk_weight` onto `refdata_weight`. Unit tests for each
- [x] 6.6 Route test matrix completion: tripped-breaker refusal parametrized over all 16 routes; budget consumption asserted per weighted family (historical, index-historical, bulk, index-bulk, Sedol, index-field) including `periodicitySelection` effect on historical weight
- [x] 6.7 Docs sync: README + `.env.example` state refined-classifier semantics, full-legacy kill-switch, historical validation, `periodicitySelection`, and the trusted-network/no-auth shared-fate assumption; remove any "category LIMIT only" wording
