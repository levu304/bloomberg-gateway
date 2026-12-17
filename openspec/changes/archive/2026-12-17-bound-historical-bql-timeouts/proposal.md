# Proposal

## Why

`BloombergApi.get_historical_data` and `BloombergApi.get_bql_data` (`Bloomberg_API/blp1.py`) loop on `session.nextEvent()` and break only on a terminal `RESPONSE`. `TIMEOUT` and `REQUEST_STATUS` events are ignored, and `nextEvent()` is called with no timeout argument, so a failed or stalled Bloomberg request blocks the route forever, tying up one Waitress thread per stuck request (issue #9, tracked separately when `field_search` was bounded in #52).

## What Changes

- Bound both event loops so each terminates with `ConnectionError` after a bounded number of `TIMEOUT` events, reusing the timeout-count pattern from `process.rec_events` (`Bloomberg_API/process.py:33-36`) and the stricter raise-and-stop semantics of `field_search` (`Bloomberg_API/blp1.py:83-160`).
- Pass a timeout to `nextEvent()` in both methods so waiting is interruptible and observable as `TIMEOUT` events; counting alone cannot fire while `nextEvent()` blocks indefinitely.
- Bound also covers streams of non-terminal non-progress events (including `REQUEST_STATUS` events carrying no failure, and `SESSION_STATUS`): a bounded run of consecutive non-progress events terminates the same way. A `PARTIAL_RESPONSE` yielding at least one parsed result resets the non-progress count but not the cumulative `TIMEOUT` count; a content-free `PARTIAL_RESPONSE` counts as non-progress.
- **BREAKING** Treat `REQUEST_STATUS` carrying `REQUEST_FAILURE` as terminal failure in both loops: raise `ConnectionError` immediately instead of ignoring the event and waiting for a `RESPONSE` that may never arrive. This diverges from `field_search`, where `REQUEST_FAILURE` ends the search and returns collected rows; issue #9 acceptance criteria require the error here. No reachable success path depends on the old behavior, since a failure event today leads only to continued waiting.
- On timeout expiry and on request failure, stop the session before raising (guarded and logged, so a stop failure neither masks the error nor vanishes silently) and clear the started flag, so events belonging to the abandoned request cannot contaminate a later call on the same instance. `ApiBB` wrappers restart the session on the next call. Each termination cause is distinguished in the abort and in logs — timeout bound, non-progress bound, and `REQUEST_FAILURE` with the failure message logged — while route-facing messages stay unchanged.
- Extract the shared bounded-loop mechanics (waiting, counting, failure detection, reasoned guarded abort) into one helper used by both loops, with each method supplying only its response parsing. This returns `get_historical_data` within the project's `pyscn` complexity/length gates (review measured the inline loops at complexity 36 / 130 SLOC against limits 27 / 100) without raising thresholds. `field_search` is unchanged: its failure semantics diverge (Decision 5) and it already sits within the gates.
- Preserve success behavior exactly: `PARTIAL_RESPONSE` rows/results are collected as today and terminal `RESPONSE` returns them unchanged, including when fewer than the bound number of `TIMEOUT` events precede it.
- Keep existing error messages and route contract: the loops' existing `except` wrappers already convert failures to `ConnectionError("Failed to retrieve historical data from Bloomberg")` and `ConnectionError("Failed to execute BQL query")`, which `/getHistorical`, `/getIndexHistorical`, and `/getBQL` already surface via their `ConnectionError` handlers. No signature or response-shape change on success.

## Capabilities

### New Capabilities

- `historical-bql-request-timeout`: Bounded completion for Bloomberg historical-data and BQL requests — both terminate with `ConnectionError` on timeout, non-progress, or request-failure event streams instead of waiting forever, and otherwise return results exactly as before.

### Modified Capabilities

- None. No existing capability covers the historical-data or BQL event loops. `field-search-timeout` governs `field_search` only (including its return-rows-on-failure rule) and is unchanged; `intraday-request-timeout` governs async intraday fetches only and is unchanged.

## Impact

- Code: `Bloomberg_API/blp1.py` only — the bounded-loop mechanics shared by `BloombergApi.get_historical_data` and `BloombergApi.get_bql_data` (one helper, per-method parsing callbacks). Subclass forwarders in `ApiBB` (`ApiBB.get_historical_data`, `ApiBB.get_bql_data`) stay unchanged and restart a stopped session via `start()`. `get_historical_data_by_index` delegates to `get_historical_data`, so a bounded failure aborts the whole multi-chunk call instead of hanging on one chunk.
- API: `/getHistorical`, `/getIndexHistorical`, and `/getBQL` can now return the existing `ConnectionError` message string within a bounded time instead of hanging. Success responses unchanged.
- Tests: new loop tests for both methods using the existing scripted fake session (`tests/test_core.py` `ScriptedSession`/`ScriptedEvent`), mirroring the `field_search` timeout tests: only-`TIMEOUT` streams, non-progress streams, `REQUEST_FAILURE` streams, exact-bound success, stop-failure masking, `timeout=500` recorded waits. Existing historical/BQL success tests must pass unchanged.
- Dependencies: none. Uses existing `blpapi` `nextEvent(timeout)` and `Event.TIMEOUT`/`REQUEST_STATUS` support.
- Out of scope: sibling loops consuming `process.rec_events` (`get_field_data`, `get_bulk_data`), which still break silently on timeout and ignore `REQUEST_FAILURE`; HTTP status-code restructuring; session lifecycle redesign; configurable timeout values.
