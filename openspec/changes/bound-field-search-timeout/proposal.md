# Proposal

## Why

`BloombergApi.field_search` (`Bloomberg_API/blp1.py:84`) loops on `session.nextEvent()` with no timeout and exits only on `REQUEST_FAILURE` or terminal `RESPONSE`. If Bloomberg never sends a terminal event, a `/getFieldSearch` request blocks forever, holding the request thread and session (issue #8).

## What Changes

- Bound the `field_search` event loop so it terminates with `ConnectionError` when no terminal event arrives within a bounded number of `TIMEOUT` events, reusing the timeout-count pattern from `process.rec_events` (`Bloomberg_API/process.py:33-36`).
- Pass a timeout to `nextEvent()` in `field_search` so waiting is interruptible and observable as `TIMEOUT` events.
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

- Code: `Bloomberg_API/blp1.py` `BloombergApi.field_search` event loop only (plus its subclass forwarder remains unchanged).
- API: `/getFieldSearch` can now return the existing `ConnectionError` message string instead of hanging. No signature, route, or response-shape change on success.
- Tests: new `field_search` loop tests with scripted fake session emitting only `TIMEOUT`/non-terminal events, plus success-path coverage. No existing test covers the loop body today (only a forwarding mock).
- Dependencies: none. Uses existing `blpapi.Event.TIMEOUT` and `nextEvent(timeout)` support.
- Out of scope: `get_historical_data` and `get_bql_data` loops (issue #9); HTTP status-code restructuring (issue #14); session lifecycle changes (issue #16).
