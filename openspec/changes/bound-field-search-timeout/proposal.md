# Proposal

## Why

`BloombergApi.field_search` (`Bloomberg_API/blp1.py:84`) loops on `session.nextEvent()` with no timeout and exits only on `REQUEST_FAILURE` or terminal `RESPONSE`. If Bloomberg never sends a terminal event, a `/getFieldSearch` request blocks forever, holding the request thread and session (issue #8).

## What Changes

- Bound the `field_search` event loop so it terminates with `ConnectionError` when no terminal event arrives within a bounded number of `TIMEOUT` events, reusing the timeout-count pattern from `process.rec_events` (`Bloomberg_API/process.py:33-36`).
- Pass a timeout to `nextEvent()` in `field_search` so waiting is interruptible and observable as `TIMEOUT` events.
- Bound also covers streams of non-`TIMEOUT` non-terminal events: consecutive non-progress events (neither `PARTIAL_RESPONSE` nor a terminal event) count toward the same `ConnectionError` termination (added after PR #52 review).
- On timeout expiry, stop the session before raising (guarded and logged, so a stop failure neither masks the timeout error nor vanishes silently), so events belonging to the abandoned request cannot contaminate a later search on the same instance (added after PR #52 review).
- Preserve current success behavior: `PARTIAL_RESPONSE` rows are collected as today and terminal `RESPONSE` returns the rows.
- Preserve current `REQUEST_FAILURE` behavior: the loop ends and collected rows are returned.
- No public API change: `ApiBB.field_search` signature and `/getFieldSearch` route contract stay unchanged. Timeout-to-`ConnectionError` already surfaces through the route's existing `ConnectionError` handler.
- No change to sibling unbounded loops in `get_historical_data` and `get_bql_data`; tracked separately as issue #9.

## Capabilities

### New Capabilities

- `field-search-timeout`: Bounded completion for Bloomberg field search — a field search terminates with `ConnectionError` when no terminal event arrives, and otherwise returns rows exactly as before.

### Modified Capabilities

<!-- None. No existing capability covers field_search. `intraday-request-timeout` governs async intraday fetches only and is unchanged. -->

## Impact

- Code: `Bloomberg_API/blp1.py` `BloombergApi.field_search` event loop only, including session stop on timeout expiry (its subclass forwarder remains unchanged).
- API: `/getFieldSearch` can now return the existing `ConnectionError` message string instead of hanging. No signature, route, or response-shape change on success.
- Tests: new `field_search` loop tests with scripted fake session emitting only `TIMEOUT`/non-terminal events, plus success-path coverage. No existing test covers the loop body today (only a forwarding mock). Post-review tests also pin the `timeout=500` argument recorded by the fake, the exact bound boundary, cumulative counting across partial responses, the non-progress stream, and post-timeout session stop/reuse.
- Dependencies: none. Uses existing `blpapi.Event.TIMEOUT` and `nextEvent(timeout)` support.
- Out of scope: `get_historical_data` and `get_bql_data` loops (issue #9); HTTP status-code restructuring (issue #14); session lifecycle changes (issue #16).
