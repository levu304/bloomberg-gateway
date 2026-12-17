# Design

## Context

- `BloombergApi.get_historical_data` (`Bloomberg_API/blp1.py:353-401`) and `BloombergApi.get_bql_data` (`Bloomberg_API/blp1.py:580-606`) send a request, then loop on `session.nextEvent()` with no timeout argument, breaking only on terminal `RESPONSE`. `TIMEOUT`, `REQUEST_STATUS`, and all other event types are ignored, so a stalled request waits forever. See proposal.md for motivation.
- With no timeout argument, `nextEvent()` blocks until an event arrives and never yields `TIMEOUT` — counting timeouts without passing `timeout=500` would never fire. `process.rec_events` (`Bloomberg_API/process.py:26,33-36`) and `BloombergApi.field_search` (`Bloomberg_API/blp1.py:99-157`) already pass `timeout=500` and count `TIMEOUT` events with bound `> 20`.
- Both loops already wrap failures: any exception in the loop becomes `ConnectionError("Failed to retrieve historical data from Bloomberg")` (`blp1.py:399-401`) or `ConnectionError("Failed to execute BQL query")` (`blp1.py:604-606`). Routes `/getHistorical`, `/getIndexHistorical`, `/getBQL` (`Bloomberg_API/app.py`) catch `ConnectionError` and return `jsonify(str(...))`; they do not catch `TimeoutError`.
- Session ownership: `BloombergApi.__init__` creates the session, `start()` is idempotent, `__del__` stops it. `ApiBB.get_historical_data` (`blp1.py:690`) and `ApiBB.get_bql_data` (`blp1.py:855`) call `start()` before forwarding, so a stopped session restarts on the next call. Routes construct a fresh `ApiBB` per request. `ApiBB.get_historical_data_by_index` loops over chunks calling `super().get_historical_data`, so raising on one chunk aborts the whole call.
- Conflict with existing spec, surfaced not smoothed over: `field-search-timeout` mandates that `REQUEST_FAILURE` ends the search and returns collected rows without raising. This change deliberately diverges for historical/BQL (Decision 5), per issue #9 acceptance criteria. `intraday-request-timeout` mandates a configurable timeout and `TimeoutError` for async fetches that own their session; those choices are not imported here (Decisions 2 and 7).
- Test harness: `ScriptedSession.nextEvent` (`tests/test_core.py:345-349`) records the timeout argument and pops scripted events instantly; `stop()` increments `stop_calls` and clears the queue, modelling real stop discarding queued events. Count-based termination is deterministically testable; wall-clock termination is not without a fake clock. Field-search tests (`tests/test_core.py:564-739`) are the template.
- Assumptions adopted from exploration, recorded for review: `REQUEST_FAILURE` raises (issue #9 explicit); non-progress streams are bounded (acceptance covers non-terminal streams generally); session stop applies on failure as well as timeout; internal constants `500` ms / `> 20`, no new parameter; existing generic error messages kept. Overturning any of these changes the design, not the specs' success outcomes.

Lightweight C4 dynamic view (component level, existing code):

```
+-------------+      +------------------+      +----------------------+
| Flask route |----->| ApiBB wrapper    |----->| BloombergApi loop    |
| /getHistorical     | start() + forward|      | nextEvent(500)       |
| /getBQL            +------------------+      +----------+-----------+
+------+------+                                       | events
       ^ ConnectionError -> jsonify(str)              v
       |                                   +----------------------+
       +-----------------------------------| blpapi Session       |
                bounded raise / RESPONSE   | TIMEOUT / PARTIAL /  |
                                           | RESPONSE / REQUEST_  |
                                           | STATUS(FAILURE)      |
                                           +----------------------+
```

## Goals / Non-Goals

**Goals:**

- Every historical-data and BQL request terminates: success on terminal `RESPONSE`, `ConnectionError` on timeout bound, non-progress bound, or `REQUEST_FAILURE`.
- Preserve success-path parsing and existing error messages/routes exactly.
- Prevent an abandoned request's queued events from contaminating a later call on the same instance.

**Non-Goals:**

- Changing `field_search`, `rec_events` consumers (`get_field_data`, `get_bulk_data`), or async intraday handling.
- Configurable timeout values, wall-clock deadlines, or new exception types.
- HTTP status-code restructuring or session lifecycle redesign.

## Decisions

### Decision 1: Count TIMEOUT events with rec_events constants

Pass `timeout=500` to `nextEvent()` and count `TIMEOUT` events; bound exceeded at `> 20` (the 21st), mirroring `rec_events` and `field_search`.

- Why: issue #9 names this pattern; consistency with the codebase's existing sync bounds; deterministic under `ScriptedSession`, which returns queued events instantly regardless of real time.
- Alternative considered: monotonic wall-clock deadline (intraday precedent). Rejected: sync loops would need clock checks per iteration, tests would busy-spin or need a fake clock, and expiry would not map to `ConnectionError` naturally (Decision 2).

### Decision 2: Raise ConnectionError through the existing wrappers

Timeout, non-progress expiry, and request failure raise inside the existing `try`, so the current `except` handlers produce the existing generic `ConnectionError` messages unchanged.

- Why: routes already render `ConnectionError` as a JSON string; no contract change. `logger.exception` in the wrapper preserves the chained cause for diagnosis.
- Alternative considered: specific "timed out" messages with passthrough re-raise (field-search shape, which has no wrapper). Rejected: extra control flow and new message strings for no observable benefit; tests can match the existing messages.

### Decision 3: Cumulative TIMEOUT counter, no reset on PARTIAL_RESPONSE

`PARTIAL_RESPONSE` does not reset the `TIMEOUT` count within one request.

- Why: a request that alternates partials and stalls must still terminate; matches `rec_events` and `field_search` semantics and the spec scenario.
- Alternative considered: reset-on-progress total bound. Rejected: a slow-drip partial stream could run unbounded.

### Decision 4: Consecutive non-progress events count toward the bound

Events that are neither `TIMEOUT`, `PARTIAL_RESPONSE`, terminal `RESPONSE`, nor `REQUEST_FAILURE` (e.g. `SESSION_STATUS`, non-failure `REQUEST_STATUS`) increment a consecutive counter with the same `> 20` bound; `PARTIAL_RESPONSE` resets only this counter.

- Why: with only Decisions 1+5, a pure `SESSION_STATUS` or non-failure `REQUEST_STATUS` stream still loops forever, violating the acceptance criterion for non-terminal streams. Mirrors `field_search` post-review design.
- Alternative considered: issue-literal minimal fix (timeout count + failure raise only). Rejected: leaves a proven infinite-loop class in both methods.

### Decision 5: REQUEST_FAILURE is terminal ConnectionError here

On `REQUEST_STATUS`, inspect messages for `REQUEST_FAILURE` (as `field_search` does at `blp1.py:108-121`); if present, raise immediately. Earlier partial results are discarded via the exception path.

- Why: issue #9 recommended fix and acceptance criteria require it. Old behavior is unreachable success: failure ignored, loop waits for a `RESPONSE` that may never come.
- Alternative considered: field-search semantics (return collected rows). Rejected: contradicts issue #9; also inconsistent outcomes (empty success vs error) for the same failure across endpoints are exactly what the issue flags. The divergence from `field-search-timeout` is recorded in Context and proposal.

### Decision 6: Stop session (guarded) before raising on abnormal termination

Timeout expiry, non-progress expiry, and request failure all stop the session and set `_started = False` before raising, guarded so a stop exception is logged and never masks the `ConnectionError`. Success path does not stop (session stays reusable; `ApiBB` forwarders already `start()` per call).

- Why: stop discards the abandoned request's queued events, preventing contamination of a later call (spec requirement). Guarded stop logs mirror `field_search` (`blp1.py:87-96`).
- Alternative considered: no stop (`rec_events` silent break leaves events queued). Rejected: later call could consume stale `RESPONSE` as its own.
- Alternative considered: `finally`-stop on every exit. Rejected: tears down the session on success too, changing reuse/performance behavior beyond this change.

### Decision 7: No new timeout parameter

Bound and wait stay internal constants (`500`, `> 20`) in both loops; no signature change.

- Why: historical `**kwargs` flow into request elements via `proc_elms`, so a `timeout` kwarg would need popping before request construction and would change request semantics; BQL would gain an asymmetric parameter. Fixed constants match both existing sync precedents.
- Alternative considered: caller-configurable timeout (intraday precedent). Rejected: scope expansion; async intraday owns its session creation, these methods do not.

## Risks / Trade-offs

- [Legitimate slow requests exceeding 21 consecutive/cumulative 500 ms waits now fail] -> Bound matches `rec_events`/`field_search` already relied on in production paths; constants are two literals to raise later if telemetry shows false expiries. ERROR-level `logger.exception` on the wrapper records each expiry.
- [`REQUEST_FAILURE` semantics change observable behavior] -> No reachable success path exists today under that event; routes already render `ConnectionError`. Flagged as BREAKING in proposal.
- [Session stop on a shared instance surprises direct `BloombergApi` callers who do not call `start()`] -> All in-repo callers go through `ApiBB` wrappers or construct per-request instances; `_started = False` makes `start()` restart explicit. Direct callers in tests use `ApiBB` for reuse scenarios (field-search precedent).

## Migration Plan

No migration. Behavior change is limited to previously-hanging requests now raising `ConnectionError` within a bounded time, rendered by existing route handlers as a JSON string. Rollback is reverting the two loop changes; no data, config, dependency, or API-version migration needed.
