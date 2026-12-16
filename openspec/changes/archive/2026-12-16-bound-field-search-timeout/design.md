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
- Assumptions adopted from exploration recommendations, recorded for review (overturning any of these changes the design, not the specs' success/failure outcomes): cumulative `TIMEOUT` counter with no reset on `PARTIAL_RESPONSE`; internal constants `500`ms / `> 20`, no new parameter; `REQUEST_FAILURE` behavior unchanged. Revised after PR #52 review: consecutive non-progress events also count toward termination (Decision 4), and the session is stopped on timeout expiry (Decision 5).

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
|     TIMEOUT          -> count++; count > 20 -> stop+raise     |
|     non-progress     -> idle++;  idle > 20  -> stop+raise     |
|     PARTIAL_RESPONSE -> append rows, idle = 0                 |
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

- `field_search` terminates with `ConnectionError` after a bounded number of `TIMEOUT` events, or a bounded run of consecutive non-progress events, with no terminal event (matching issue #8 acceptance criteria, extended after PR #52 review), and stops the session so no stale event survives into a later search.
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

### Decision 4: Consecutive non-progress events count toward the bound (revised after PR #52 review)

Two counters, same bound (`> 20`): the cumulative `TIMEOUT` counter from Decision 3 (never reset within one search), and a consecutive non-progress counter for events that are neither `TIMEOUT`, `PARTIAL_RESPONSE`, nor terminal (`SESSION_STATUS`, non-failure `REQUEST_STATUS`). `PARTIAL_RESPONSE` resets only the non-progress counter. Either counter exceeding the bound raises `ConnectionError` (and stops the session, Decision 5).

- Why: PR #52 review found the original TIMEOUT-only bound still loops forever on a non-TIMEOUT non-terminal stream — the same hang class as issue #8 through different event types, contradicting the spec's termination guarantee. Counting non-progress events is deterministic with `ScriptedSession`, like the TIMEOUT counter. Resetting the non-progress counter on progress makes it an idle bound, so status-heavy-but-progressing searches do not abort.
- Alternative considered: single unified counter reset by `PARTIAL_RESPONSE` for both TIMEOUT and non-progress events. Rejected: silently reverses Decision 3's cumulative TIMEOUT semantics mirrored from `rec_events`.
- Alternative considered: monotonic wall-clock deadline backstop. Rejected as before: fake session returns instantly, so tests would need a fake clock; count-based termination stays deterministic.

### Decision 5: Stop the session on timeout expiry (revised after PR #52 review)

Bound expiry stops the session (`session.stop()`, `_started = False`) before raising `ConnectionError`. Success and `REQUEST_FAILURE` exits do not stop the session.

- Why: PR #52 review found raising leaves the abandoned request's late `PARTIAL_RESPONSE`/`RESPONSE` events queued; the loop ignores correlation IDs, so a later search on the same instance would consume the stale terminal event and return another request's rows. Stopping discards the abandoned request's remaining events at the session level — the only place they can be discarded reliably. `_started = False` lets the next `ApiBB.field_search` call re-run `start()`; if `blpapi` cannot restart a stopped session, that start fails through the existing `ConnectionError` path — a safe failure, never wrong rows. The sole production caller (route) creates a fresh `ApiBB` per request, so production behavior is unchanged.
- Guard (added after `c7b8f99` review): the stop attempt is wrapped so a `session.stop()` failure cannot mask the timed-out `ConnectionError` (the route catches only `ConnectionError`/`ValueError`); `_started = False` reset and the raise proceed regardless of stop outcome. The stop failure is logged (`logger.exception`) so the degraded stale-event discard guarantee — a session whose stop failed may still hold queued events — stays diagnosable (logging added after `c885baa` review).
- Alternative considered: drain events until the abandoned request's terminal event before raising. Rejected: a never-terminating abandoned request reintroduces the hang on the timeout path itself, and correlation-based filtering adds machinery this loop does not have.
- Alternative considered: poison the instance (mark unusable, no stop). Rejected: session still holds queued stale events and instance is dead until GC; stop + restart keeps the reuse contract honest.
- Alternative considered: original no-stop decision. Rejected after review: its premise ("instance remains usable") was unproven — usability was exactly what the stale queued events broke.

### Decision 6: No new timeout parameter

Constants `500` (ms per wait) and `> 20` (max timeouts) are inline/internal, matching `rec_events` defaults. No parameter added to `BloombergApi.field_search` or `ApiBB.field_search`; no route param.

- Why: Issue #8 requires no configurability. Tests control termination via scripted queue length, not duration. YAGNI: no caller asks for a different bound.
- Alternative considered: intraday-style validated `timeout` parameter threaded through `ApiBB` and route. Rejected: new public surface, validation spec, and route wiring for no identified need. Adding a parameter later is backwards-compatible.
- Review note (PR #52): constants `500` / `> 20` now duplicate `process.rec_events`. Extraction of shared constants is deferred to issue #9, which bounds the sibling loops where a third copy would otherwise appear; no extraction in this change.

### Decision 7: `REQUEST_FAILURE` behavior unchanged

`REQUEST_FAILURE` still prints the message, ends the loop, and returns rows collected so far; it does not raise.

- Why: Issue #8 acceptance criteria cover only timeout termination and unchanged success. Changing failure signaling is a separate contract decision (cf. issue #15 on service-open failures).
- Alternative considered: raise `ConnectionError` on `REQUEST_FAILURE`. Rejected: scope expansion, observable behavior change beyond the issue.

## Risks / Trade-offs

- [Status-heavy legitimate search exceeds 20 consecutive non-progress events and aborts] → Accepted per revised Decision 4. Bound mirrors the TIMEOUT bound (~10.5s of consecutive idle waits); `PARTIAL_RESPONSE` resets the counter. Mitigation if observed: raise the non-progress bound separately from the TIMEOUT bound.
- [`blpapi` session cannot restart after `stop()`] → Accepted per revised Decision 5: next search fails safe via the existing start-failure `ConnectionError`, never returns stale rows. Verify restart behavior at apply time (task 5.2); if restart is unsupported, the follow-up is documenting single-use-after-timeout, not resuming event consumption.
- [Legitimate slow search accumulates >20 timeouts across partials and aborts early] → Accepted per Decision 3. Real bound is ~10.5s of cumulative idle wait; field search responses are small. Mitigation if observed: reset counter on `PARTIAL_RESPONSE`.
- [`ConnectionError` here vs `TimeoutError` for intraday fetches looks inconsistent] → Deliberate, documented in Decision 2. Route contract decides today; taxonomy unification belongs to a cross-cutting change (#14).
- [Fake session ignores timeout argument, so unit tests prove count logic, not real 500ms waits] → Mitigated for argument regression: fake records `nextEvent` timeout arguments and tests assert `timeout=500` on every call (task 4.1), so removing the argument fails tests. Accepted residual: real `blpapi` `TIMEOUT` cadence is vendor behavior; no live-terminal test available in CI.
- [Coverage ratchet: `blp1.py` is omitted from coverage in `pyproject.toml` until loop paths are tested] → New loop tests move toward the documented exit criterion; do not remove the omit entry in this change unless the >=70% total still holds (assess at apply time).

## Migration Plan

No migration. Behavior change is limited to previously-hanging searches now raising `ConnectionError`, which the existing route already renders as a JSON string response. Rollback is reverting the `field_search` loop change; no data, config, or API-version migration needed.
