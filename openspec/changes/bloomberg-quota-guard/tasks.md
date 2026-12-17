# Tasks

## 1. Quota guard state and settings

- [x] 1.1 Add `Bloomberg_API/quota_guard.py`: thread-safe `QuotaGuard` with lazy process-local daily rollover (breaker clears and consumed hits reset when the local date advances), `admit(weight) -> bool`, `trip()`, `remaining()`, and next-midnight/`Retry-After` computation; pure functions for route weights (refdata/index-field tickers × fields, historical tickers × fields × estimated periods rounded up, bulk tickers × fields nominal, all other routes 0)
- [x] 1.2 Add `resolve_quota_settings(config)` to `Bloomberg_API/utils.py` mirroring `resolve_pool_settings`: `BLOOMBERG_DAILY_HIT_BUDGET` positive int else `None` (breaker-only), `BLOOMBERG_QUOTA_GUARD_ENABLED=off` disables the guard; invalid values never raise
- [x] 1.3 Unit tests (no terminal): admission consumes weight and refuses over-budget without consuming, disabled budget admits everything with breaker clear, trip refuses all weights, rollover clears breaker and counter, invalid settings fall back, concurrent admits never overshoot budget

## 2. Upstream LIMIT detection

- [x] 2.1 Add `QuotaExceededError(ConnectionError)` and a single `responseError` classifier (category `LIMIT`) shared by all consumers in `Bloomberg_API/blp1.py` and `Bloomberg_API/process.py`
- [x] 2.2 Hook classifier into refdata/bulk/index paths consuming via `rec_events`/`process_ref` so a LIMIT response raises `QuotaExceededError` instead of yielding empty results; preserve existing abnormal-completion session discard semantics
- [x] 2.3 Hook classifier into guarded consumers in `blp1.py` (historical, index historical, BQL, field search)
- [x] 2.4 Hook classifier into `Bloomberg_API/async_handler.py` bar/tick RESPONSE handling: record LIMIT and raise `QuotaExceededError` from the fetch instead of print-and-continue empty success
- [x] 2.5 Fake-`blpapi` tests per path: LIMIT `responseError` raises quota error (not empty success, not generic message); non-LIMIT `responseError` behavior unchanged

## 3. Route integration (HTTP 429 hard refuse)

- [x] 3.1 In `Bloomberg_API/app.py`, construct the shared `QuotaGuard` from resolved settings next to `session_pool`; add one helper returning the 429 response (`{"error": "bloomberg_daily_quota_exceeded", "reset_at": <next local midnight ISO>}` + `Retry-After` header)
- [x] 3.2 Per route, after existing validation and before `session_pool.acquire()`: compute weight, call `admit(weight)`, return 429 helper on refusal; catch `QuotaExceededError` before `ConnectionError`, call `guard.trip()`, return the same 429
- [x] 3.3 Apply to all routes, including weight-0 paths (intraday, BQL, field search, index members, vwap, stock info, getInfo): breaker refusal still applies when budget counting is disabled
- [x] 3.4 Route tests: 429 body/headers exact shape, refused request leases no pool slot and sends nothing (fake pool/session counters), tripping request itself returns 429, validation 400 still precedes quota refusal, guard-disabled mode restores legacy behavior

## 4. Documentation and configuration

- [x] 4.1 Document `BLOOMBERG_DAILY_HIT_BUDGET` (unset = breaker-only) and `BLOOMBERG_QUOTA_GUARD_ENABLED` in `Bloomberg_API/.env.example`
- [x] 4.2 Update `README.md`: quota behavior, per-process in-memory state and single-process constraint, kill-switch rollback, and the `WAPI<GO>` procedure (record cap/used/reset, snapshot daily for 5–10 days, derive human reserve, set budget = cap − reserve)

## 5. Terminal-host verification (ops follow-ups, breaker-only ships first)

- [ ] 5.1 On the terminal host, capture a genuine LIMIT `responseError` payload with a raw BLPAPI probe at the next natural seat exhaustion (do not manufacture one by burning quota); confirm classifier key path/casing per service and adjust if needed
- [ ] 5.2 Record `WAPI<GO>` daily cap, reset timezone vs container `TZ`, and daily used totals; confirm reset boundary matches process-local midnight assumption
- [ ] 5.3 After 5–10 days of snapshots, set `BLOOMBERG_DAILY_HIT_BUDGET` from derived human reserve; sanity-check historical weight estimates against observed daily hit deltas for known requests
