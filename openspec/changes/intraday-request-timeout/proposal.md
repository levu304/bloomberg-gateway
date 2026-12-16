# Proposal

## Why

`process_intra` in `Bloomberg_API/async_handler.py` waits with `while not handler.bEnd: await asyncio.sleep(0)` and no deadline. `bEnd` is set only on `RESPONSE`, so session-start failure, service-open failure, or a bad ticker spins a coroutine forever, pinning CPU and hanging the HTTP request until Waitress threads (27, `app.py`) exhaust under repeat calls (issue #7: https://github.com/levu304/bloomberg-gateway/issues/7).

## What Changes

- Add a monotonic deadline to `process_intra`, configurable through an internal `timeout` parameter, so every intraday tick/bar fetch terminates within a bounded time.
- Set terminal failure state in both event handlers on session/service failure messages (`SessionStartupFailure`, `SessionTerminated`, `ServiceOpenFailure`), so failed starts fail fast instead of waiting for the deadline.
- Always stop the Bloomberg session on exit (success, failure, deadline, cancellation).
- **BREAKING**: on deadline expiry or terminal failure, `process_intra` raises instead of returning collected (possibly empty) prices. Partial prices are discarded and the existing cancellation pin test changes accordingly. Callers that relied on an empty list for a failed fetch now receive an exception; `blp1.get_intraday_data` already logs and drops per-ticker exceptions via `asyncio.gather(return_exceptions=True)`, so unaffected tickers still return.

## Capabilities

### New Capabilities
- `intraday-request-timeout`: Bounded completion of async intraday tick/bar fetches — deadline enforcement, fail-fast terminal states, and error propagation on expiry/failure.

### Modified Capabilities
- None. Existing `quality-gates` requirements already demand behavioral tests for timeout and session-failure paths; this change adds the behavior and its tests without altering that spec.

## Impact

- Code: `Bloomberg_API/async_handler.py` (`process_intra` plus both handlers), `tests/test_core.py` (replace cancellation pin, add deadline and failure-path tests).
- No HTTP surface change: `timeout` stays internal and is not added to `INTRADAY_ALLOWED_KEYS`; `app.py` routes and `blp1.py` signatures unchanged.
- Assumption: default deadline 60 seconds, internal-only, pending production latency evidence. No latency metrics exist in the repo; long legitimate windows must be checked against this default before apply.
