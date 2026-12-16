# Tasks

Sections 1–3 were completed against the pre-review plan (PR #52). Sections 4–6 were added after PR #52 code review and completed; task 1.1's queued-RESPONSE assertion is superseded by task 4.2. Section 7 was added after the `c7b8f99` follow-up review and is complete. Section 8 was added after the `c885baa` review and is unchecked. Task 6.1's gate includes `ruff format --check` (added after `c7b8f99` failed the format gate that a lint-only local run missed; fixed in `f22f6af`).

## 1. Failing tests for the bounded field-search loop

- [x] 1.1 Add a timeout test in `tests/test_core.py` using `_make_api` and `ScriptedSession(open_service_result=True)` queued with more `TIMEOUT` events than the bound (e.g. 25) followed by a `RESPONSE`: assert `api.field_search(...)` raises `ConnectionError` and the late `RESPONSE` remains unconsumed in `session.queue`. Verify the test fails against current code (current loop consumes the late `RESPONSE` and returns rows instead of raising).
- [x] 1.2 Add success/preserved-behavior tests in `tests/test_core.py` using `ScriptedMessage(payload={"fieldData": [...]})`: (a) `PARTIAL_RESPONSE` rows then terminal `RESPONSE` returns all rows; (b) fewer `TIMEOUT`s than the bound then `RESPONSE` returns rows; (c) `REQUEST_STATUS`/`REQUEST_FAILURE` ends the search without raising and returns rows collected so far. Verify (a) and (c) pass against current code and (b) passes after task 2.1; all pass after task 2.1.

## 2. Bound the `field_search` event loop

- [x] 2.1 In `BloombergApi.field_search` (`Bloomberg_API/blp1.py:62-128`), pass `timeout=500` to `session.nextEvent(...)`, count `TIMEOUT` events cumulatively (no reset on `PARTIAL_RESPONSE`, mirroring `process.rec_events`), and raise `ConnectionError` when the count exceeds 20. Leave `PARTIAL_RESPONSE`/`RESPONSE` row handling, `REQUEST_FAILURE` handling, session ownership (no `session.stop()`), and the `ApiBB.field_search` forwarder unchanged. Verify tasks 1.1 and 1.2 pass.
- [x] 2.2 Confirm no other call site needs changes: `ApiBB.field_search` (`blp1.py:583-591`), `/getFieldSearch` route (`Bloomberg_API/app.py:30-39`), and `Handle_BB_API/field_search.py` client require no edits for the new `ConnectionError` path. Verify by inspection and by the route tests in `tests/test_routes.py` still passing.

## 3. Verification

- [x] 3.1 Run the new `field_search` tests plus the neighboring `rec_events` and route suites: `pytest tests/test_core.py -k field_search tests/test_routes.py` — verify all pass with no hang and no queue-exhaustion `AssertionError`.
- [x] 3.2 Run the full test suite and the configured quality gates for the touched files (`pytest`, `ruff check`, `mypy` as configured in `pyproject.toml`) — verify no regressions. Note the `blp1.py` coverage-omit ratchet in `pyproject.toml`: keep the omit entry unless including `blp1.py` keeps total coverage >= 70%.
- [x] 3.3 Run `openspec validate "bound-field-search-timeout" --type change --strict` — verify it passes with no errors.

## Workflow follow-up

## 4. Review-finding tests (PR #52 review)

- [x] 4.1 Extend `ScriptedSession` in `tests/test_core.py` to record every `nextEvent(timeout=...)` argument. Assert in the `field_search` timeout tests that every recorded call used `timeout=500`, so removing the argument from `nextEvent(timeout=500)` fails tests (the fake previously ignored the argument).
- [x] 4.2 Update `test_field_search_only_timeouts_raise_connection_error_issue8`: after the raise, assert the session was stopped (`stop_calls >= 1`) and the abandoned request's queued events were discarded by the fake's stop semantics (extend `ScriptedSession.stop()` to clear `queue`, modelling real session discard). Removing the old "late RESPONSE stays queued" assertion.
- [x] 4.3 Add boundary and cumulative-semantics tests: (a) exactly 20 `TIMEOUT` events then `RESPONSE` returns rows without raising; (b) `PARTIAL_RESPONSE` events interleaved with `TIMEOUT` events exceeding the bound cumulatively raises `ConnectionError`.
- [x] 4.4 Add non-progress stream tests: only `SESSION_STATUS` events, and only non-failure `REQUEST_STATUS` events, each exceeding the consecutive bound raise `ConnectionError` (with session stopped); a progress event (`PARTIAL_RESPONSE`) between status events resets the consecutive count.
- [x] 4.5 Add post-timeout reuse test: after a timeout raise and session stop, a later search on the same instance (via `ApiBB.field_search` start path) returns only its own rows and no row from the abandoned request's late `RESPONSE`.
- [x] 4.6 Add route test in `tests/test_routes.py`: fake `ApiBB.field_search` raising `ConnectionError` on `GET /getFieldSearch` returns HTTP 200 with the message as a JSON string (mirroring the existing `ValueError` route test).

## 5. Implementation adjustments (`Bloomberg_API/blp1.py` `field_search` only)

- [x] 5.1 Add a consecutive non-progress counter: events that are neither `TIMEOUT`, `PARTIAL_RESPONSE`, nor terminal increment it; `PARTIAL_RESPONSE` resets it to 0; exceeding 20 raises the same `ConnectionError` as TIMEOUT expiry. Leave the cumulative `TIMEOUT` counter (Decision 3) unchanged.
- [x] 5.2 On either bound expiry, stop the session and set `_started = False` before raising `ConnectionError`. Do not stop on success or `REQUEST_FAILURE` exits. Verify: `__del__` double-stop after explicit stop is safe, and a stopped session either restarts via `start()` on the next search or fails safe through the existing start-failure `ConnectionError` path — never delivering stale events.
- [x] 5.3 No constants extraction in this change: shared `500` / `> 20` constants are deferred to issue #9 (design Decision 6 review note).

## 6. Re-verification

- [x] 6.1 Run the full test suite plus quality gates for touched files (`pytest`, `ruff check`, `ruff format --check`, `mypy` as configured) — verify all pass, including new sections 4–5 tests with no queue-exhaustion `AssertionError`.
- [x] 6.2 Run `openspec validate "bound-field-search-timeout" --type change --strict` — verify it passes.

## 7. Follow-up review hardening (`c7b8f99` review)

- [x] 7.1 Guard the session stop in `_raise_timed_out` (`Bloomberg_API/blp1.py`): wrap `session.stop()` so a stop failure cannot mask the timeout `ConnectionError`; `_started = False` reset and the raise proceed regardless of stop outcome. Extend `ScriptedSession` with a configurable stop error and add a test: stop raises, search still raises timed-out `ConnectionError` and `_started is False`.
- [x] 7.2 Pin no-stop on non-expiry exits: assert `session.stop_calls == 0` in the partial+response success test and the `REQUEST_FAILURE` test in `tests/test_core.py`.
- [x] 7.3 Re-verification: full `pytest`, `ruff check`, `ruff format --check`, `mypy`, and `openspec validate "bound-field-search-timeout" --type change --strict` all pass.

## 8. Stop-failure logging (`c885baa` review)

- [x] 8.1 Replace the silent `pass` in `_raise_timed_out`'s except block (`Bloomberg_API/blp1.py`) with `logger.exception("Failed to stop Bloomberg session on field search timeout")`. Extend `test_field_search_stop_failure_does_not_mask_timeout_error` with `caplog` assertions: an error-level record for the stop failure carrying exception info is emitted, alongside the existing timed-out `ConnectionError` and `_started is False` assertions.
- [x] 8.2 Re-verification: full `pytest`, `ruff check`, `ruff format --check`, `mypy`, and `openspec validate "bound-field-search-timeout" --type change --strict` all pass.

## Workflow follow-up

- Sync the `field-search-timeout` delta spec to main specs and archive the change after section 8 completes and implementation review passes, per project config archive guidance.
