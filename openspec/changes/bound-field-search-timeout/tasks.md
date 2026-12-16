# Tasks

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

- Sync the `field-search-timeout` delta spec to main specs and archive the change after implementation review, per project config archive guidance.
