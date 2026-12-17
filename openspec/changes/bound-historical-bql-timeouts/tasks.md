# Tasks

## 1. Historical data loop bound

- [ ] 1.1 In `BloombergApi.get_historical_data` (`Bloomberg_API/blp1.py:360`), pass `timeout=500` to `nextEvent()`; add cumulative `TIMEOUT` counter (`> 20` raises, `PARTIAL_RESPONSE` does not reset it) and consecutive non-progress counter (`> 20` raises, `PARTIAL_RESPONSE` resets only this counter); treat `REQUEST_STATUS` carrying `REQUEST_FAILURE` as terminal raise; on abnormal termination stop the session guarded (log stop failure, set `_started = False`) before raising so the existing wrapper produces `ConnectionError("Failed to retrieve historical data from Bloomberg")`. Leave `PARTIAL_RESPONSE`/`RESPONSE` parsing untouched. Verify: task 1.2 tests pass.
- [ ] 1.2 Add historical loop tests in `tests/test_core.py` with `ScriptedSession` mirroring `field_search` tests: only-`TIMEOUT` stream raises `ConnectionError` with `stop_calls == 1` and recorded waits `[500] * 21`; cumulative timeouts across partials raise; only-`SESSION_STATUS` stream raises; only non-failure `REQUEST_STATUS` stream raises; `REQUEST_FAILURE` raises both as first event and after a partial; partial-then-`RESPONSE` returns rows unchanged; `RESPONSE` exactly at the bound returns rows; stop failure does not mask the error (logged, original `ConnectionError` raised); later call on same instance after timeout returns only its own rows. Verify: `pytest tests/test_core.py -k historical` passes, including pre-existing historical tests unchanged.

## 2. BQL loop bound

- [ ] 2.1 In `BloombergApi.get_bql_data` (`Bloomberg_API/blp1.py:585`), apply the same pattern as 1.1: `nextEvent(timeout=500)`, cumulative `TIMEOUT` counter (`> 20`), consecutive non-progress counter (`> 20`, reset by `PARTIAL_RESPONSE` only), `REQUEST_FAILURE` terminal raise, guarded session stop + `_started = False` before raising so the existing wrapper produces `ConnectionError("Failed to execute BQL query")`. Leave `PARTIAL_RESPONSE`/`RESPONSE` parsing and `idColumn` handling untouched. Verify: task 2.2 tests pass.
- [ ] 2.2 Add BQL loop tests in `tests/test_core.py` with `ScriptedSession`: only-`TIMEOUT` stream raises `ConnectionError` with `stop_calls == 1` and recorded waits `[500] * 21`; only-`SESSION_STATUS` stream raises; only non-failure `REQUEST_STATUS` stream raises; `REQUEST_FAILURE` raises both as first event and after a partial (partial results not returned); partial-then-`RESPONSE` returns results unchanged. Verify: `pytest tests/test_core.py -k bql` passes, including pre-existing BQL tests unchanged.

## 3. Verification

- [ ] 3.1 Run the full test suite (`pytest`) and confirm all tests pass, including `field_search` timeout tests and route tests, with no existing test modified. Verify: pytest exit code 0.
- [ ] 3.2 Run `openspec validate --change "bound-historical-bql-timeouts"` and confirm it passes with the delta spec at `specs/historical-bql-request-timeout/spec.md`. Verify: validate output reports the change valid.

## Workflow follow-up

- Sync delta specs to main specs (`openspec sync`) before archiving, per project archive guidance in `openspec/config.yaml`.
- Archive the change after implementation review; confirm issue #9 acceptance criteria and close the issue.
