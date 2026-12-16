# Design

## Context

See proposal.md for motivation. Current state, verified in code:

- `BloombergApi.field_search` (`Bloomberg_API/blp1.py:62-128`) sends a `FieldSearchRequest` on `//blp/apiflds`, then loops on `session.nextEvent()` with no timeout argument (line 85). Loop exits on `REQUEST_FAILURE` (prints message, returns collected rows) or terminal `RESPONSE`.
- `process.rec_events` (`Bloomberg_API/process.py:10-40`) already implements the pattern issue #8 cites: `session.nextEvent(timeout=500)`, increments a counter per `TIMEOUT` event, breaks when count `> 20` (21st timeout). Its counter is cumulative — it is not reset by `PARTIAL_RESPONSE` — and non-`TIMEOUT`, non-response events are consumed without counting. Existing tests pin this behavior (`tests/test_core.py:463-502`).
- `blpapi.Session.nextEvent(timeout)` accepts an optional millisecond timeout (`Bloomberg_API/blpapi/__init__.pyi:97`); with no argument it blocks until an event arrives and never yields `TIMEOUT`.
- Route contract: `/getFieldSearch` (`Bloomberg_API/app.py:30-39`) catches `ValueError` and `ConnectionError` and returns `jsonify(str(...))`. It does not catch `TimeoutError`.
- Session ownership: `field_search` does not create or stop the session. `BloombergApi.__init__` creates it, `start()` is idempotent, `__del__` stops it. `ApiBB.field_search` (`blp1.py:583-591`) only calls `start()` and forwards. Contrast `process_intra` (`async_handler.py:295-334`), which creates its own session and stops it in `finally`.
- Conflict with existing spec: `intraday-request-timeout` mandates configurable timeout, monotonic deadline, `TimeoutError`, and session stop — for async intraday fetches that own their session. This change deliberately does not import those choices; rationale under Decisions. The inconsistency is surfaced here, not silently resolved.
- Test harness: `ScriptedSession.nextEvent` (`tests/test_core.py:327-330`) ignores its timeout argument, pops scripted events, and raises `AssertionError` when the queue empties. Count-based termination is therefore deterministically testable; wall-clock deadline termination is not, without a fake clock. No existing test exercises the `field_search` loop body (only a forwarding mock at `tests/test_core.py:1306-1309`).
- Assumptions adopted from exploration recommendations, recorded for review (overturning any of these changes the design, not the specs' success/failure outcomes): cumulative counter with no reset on `PARTIAL_RESPONSE`; only `TIMEOUT` events count; internal constants `500`ms / `> 20`, no new parameter; session not stopped on timeout; `REQUEST_FAILURE` behavior unchanged.

Component view (lightweight C4-inspired; one container, internal components only where the bound lives):

```text
+---------------------------------------------------------------+
| Flask app (Bloomberg_API/app.py)                              |
|   GET /getFieldSearch  -- catches ConnectionError --> jsonify |
+-------------------------------+-------------------------------+
                                |
                                v
+---------------------------------------------------------------+
| ApiBB.field_search (blp1.py:583)                              |
|   start() [idempotent] -> super().field_search(search_spec)   |
+-------------------------------+-------------------------------+
                                |
                                v
+---------------------------------------------------------------+
| BloombergApi.field_search (blp1.py:62)                        |
|   sendRequest(FieldSearchRequest)                             |
|   LOOP: nextEvent(timeout=500)                                |
|     TIMEOUT          -> count++; count > 20 -> raise          |
|     PARTIAL_RESPONSE -> append rows                           |
|     RESPONSE         -> return rows                           |
|     REQUEST_FAILURE  -> return rows collected so far          |
+-------------------------------+-------------------------------+
                                |
                                v
                    blpapi.Session -> Bloomberg //blp/apiflds
                    (tests: ScriptedSession fake replaces Session)
```

Boundaries: route owns HTTP/error mapping (unchanged); `ApiBB` owns start lifecycle (unchanged); `BloombergApi.field_search` owns the event loop and the new bound; `blpapi.Session` owns event delivery. Session creation/stop stays outside `field_search`.

## Goals / Non-Goals

**Goals:**

- `field_search` terminates with `ConnectionError` after a bounded number of `TIMEOUT` events with no terminal event, matching issue #8 acceptance criteria.
- Success and `REQUEST_FAILURE` observable behavior unchanged.
- Deterministic unit tests with the existing `ScriptedSession` harness: timeout-only queue raises; `PARTIAL_RESPONSE` + `RESPONSE` returns rows.

**Non-Goals:**

- Bounding sibling loops `get_historical_data` (`blp1.py:329`) and `get_bql_data` (`blp1.py:549`) — issue #9.
- Configurable timeout parameter, route query param, or config plumbing.
- Changing `rec_events` semantics (including its silent-break on timeout, or its dead `SessionTerminated` check tracked in issue #20).
- Session lifecycle rework (issue #16) or HTTP status restructuring (issue #14).
- Unifying `TimeoutError` vs `ConnectionError` taxonomy across intraday and field search.

## Decisions

### Decision 1: Count `TIMEOUT` events, mirror `rec_events` constants

Use `nextEvent(timeout=500)` and raise on the 21st `TIMEOUT` event (counter `> 20`), reusing the exact pattern and constants from `process.rec_events`.

- Why: Issue #8 recommended fix names this pattern verbatim. Consistency with the codebase's one existing sync timeout mechanism. Deterministic with `ScriptedSession`, whose fake returns queued events instantly regardless of the timeout argument.
- Alternative considered: monotonic wall-clock deadline (intraday precedent in `async_handler.py:325-328`). Rejected: sync loop would need `time.monotonic()` checks per iteration; with the fake session returning instantly, tests would busy-spin to a real deadline or need a fake clock. Also yields no natural exception type match (Decision 2).
- Alternative considered: total elapsed bound derived from count that resets on progress. See Decision 3.

### Decision 2: Raise `ConnectionError` on bound expiry

Timeout expiry raises `ConnectionError`, unlike `rec_events` (silent break, partial results returned) and unlike intraday fetches (`TimeoutError`).

- Why: Issue #8 acceptance criterion requires `ConnectionError`. The `/getFieldSearch` route already handles `ConnectionError` by returning the message as JSON; `TimeoutError` would propagate uncaught to a Flask 500. `field_search` already raises `ConnectionError` for session-start failure (`blp1.py:46,59`), so the type is native to this class.
- Alternative considered: silent break returning collected rows like `rec_events`. Rejected: caller cannot distinguish "no fields exist" from "Bloomberg never answered"; issue explicitly requires the raise.
- Alternative considered: `TimeoutError` for consistency with `intraday-request-timeout` spec. Rejected for this change: would also require route changes, expanding scope into issue #14 territory. Flagged inconsistency for a future taxonomy change, not resolved here.

### Decision 3: Cumulative counter, no reset on `PARTIAL_RESPONSE`

Counter increments on every `TIMEOUT` and is never reset within one search, exactly as in `rec_events`.

- Why: Mirror existing pinned behavior; smallest diff; field search is a single small request, so >20 cumulative idle timeouts with intermittent partials is not a realistic legitimate pattern.
- Alternative considered: reset counter on `PARTIAL_RESPONSE` (true idle bound). Rejected for now: diverges from `rec_events`, and no evidence of a legitimate >10.5s-idle-but-progressing field search. Recorded assumption; if review prefers idle semantics, change is one line plus a test scenario interleaving partials and timeouts.

### Decision 4: Only `TIMEOUT` events count toward the bound

Non-`TIMEOUT`, non-terminal events (`SESSION_STATUS`, non-failure `REQUEST_STATUS`) are consumed and ignored, as in `rec_events`.

- Why: Mirrors the one existing pattern; such events are discrete lifecycle notifications, not a forever-stream in real `blpapi` operation. Issue #8 test criterion ("fake session emitting only TIMEOUT/non-terminal events") is satisfied by the `TIMEOUT` stream test.
- Alternative considered: count every non-progress iteration. Rejected for now: deviates from `rec_events`, whose tests pin consume-and-continue for status events, and risks false aborts on status-heavy-but-legitimate waits. Residual risk documented under Risks.

### Decision 5: Do not stop the session on timeout

Bound expiry raises without calling `session.stop()`.

- Why: `field_search` does not own the session (see Context). A reused `BloombergApi` instance must remain usable after a failed search. The intraday spec's stop-on-every-exit rule applies to `process_intra`, which creates and owns its session.
- Alternative considered: stop session in `finally` like `process_intra`. Rejected: breaks instance reuse and conflates this fix with session-lifecycle issue #16.

### Decision 6: No new timeout parameter

Constants `500` (ms per wait) and `> 20` (max timeouts) are inline/internal, matching `rec_events` defaults. No parameter added to `BloombergApi.field_search` or `ApiBB.field_search`; no route param.

- Why: Issue #8 requires no configurability. Tests control termination via scripted queue length, not duration. YAGNI: no caller asks for a different bound.
- Alternative considered: intraday-style validated `timeout` parameter threaded through `ApiBB` and route. Rejected: new public surface, validation spec, and route wiring for no identified need. Adding a parameter later is backwards-compatible.

### Decision 7: `REQUEST_FAILURE` behavior unchanged

`REQUEST_FAILURE` still prints the message, ends the loop, and returns rows collected so far; it does not raise.

- Why: Issue #8 acceptance criteria cover only timeout termination and unchanged success. Changing failure signaling is a separate contract decision (cf. issue #15 on service-open failures).
- Alternative considered: raise `ConnectionError` on `REQUEST_FAILURE`. Rejected: scope expansion, observable behavior change beyond the issue.

## Risks / Trade-offs

- [Stream of non-`TIMEOUT` non-terminal events forever still loops unbounded] → Accepted residual risk per Decision 4, mirroring `rec_events`. Mitigation if observed: count non-progress iterations in a follow-up; spec's timeout requirement remains testable either way.
- [Legitimate slow search accumulates >20 timeouts across partials and aborts early] → Accepted per Decision 3. Real bound is ~10.5s of cumulative idle wait; field search responses are small. Mitigation if observed: reset counter on `PARTIAL_RESPONSE`.
- [`ConnectionError` here vs `TimeoutError` for intraday fetches looks inconsistent] → Deliberate, documented in Decision 2. Route contract decides today; taxonomy unification belongs to a cross-cutting change (#14).
- [Fake session ignores timeout argument, so unit tests prove count logic, not real 500ms waits] → Accepted: same limitation as pinned `rec_events` tests. Real `blpapi` `TIMEOUT` cadence is vendor behavior; no live-terminal test available in CI.
- [Coverage ratchet: `blp1.py` is omitted from coverage in `pyproject.toml` until loop paths are tested] → New loop tests move toward the documented exit criterion; do not remove the omit entry in this change unless the >=70% total still holds (assess at apply time).

## Migration Plan

No migration. Behavior change is limited to previously-hanging searches now raising `ConnectionError`, which the existing route already renders as a JSON string response. Rollback is reverting the `field_search` loop change; no data, config, or API-version migration needed.
