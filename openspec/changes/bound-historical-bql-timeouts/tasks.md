# Tasks

## 1. Historical data loop bound

- [x] 1.1 In `BloombergApi.get_historical_data` (`Bloomberg_API/blp1.py:360`), pass `timeout=500` to `nextEvent()`; add cumulative `TIMEOUT` counter (`> 20` raises, `PARTIAL_RESPONSE` does not reset it) and consecutive non-progress counter (`> 20` raises, `PARTIAL_RESPONSE` resets only this counter); treat `REQUEST_STATUS` carrying `REQUEST_FAILURE` as terminal raise; on abnormal termination stop the session guarded (log stop failure, set `_started = False`) before raising so the existing wrapper produces `ConnectionError("Failed to retrieve historical data from Bloomberg")`. Leave `PARTIAL_RESPONSE`/`RESPONSE` parsing untouched. Verify: task 1.2 tests pass.
- [x] 1.2 Add historical loop tests in `tests/test_core.py` with `ScriptedSession` mirroring `field_search` tests: only-`TIMEOUT` stream raises `ConnectionError` with `stop_calls == 1` and recorded waits `[500] * 21`; cumulative timeouts across partials raise; only-`SESSION_STATUS` stream raises; only non-failure `REQUEST_STATUS` stream raises; `REQUEST_FAILURE` raises both as first event and after a partial; partial-then-`RESPONSE` returns rows unchanged; `RESPONSE` exactly at the bound returns rows; stop failure does not mask the error (logged, original `ConnectionError` raised); later call on same instance after timeout returns only its own rows. Verify: `pytest tests/test_core.py -k historical` passes, including pre-existing historical tests unchanged.

## 2. BQL loop bound

- [x] 2.1 In `BloombergApi.get_bql_data` (`Bloomberg_API/blp1.py:585`), apply the same pattern as 1.1: `nextEvent(timeout=500)`, cumulative `TIMEOUT` counter (`> 20`), consecutive non-progress counter (`> 20`, reset by `PARTIAL_RESPONSE` only), `REQUEST_FAILURE` terminal raise, guarded session stop + `_started = False` before raising so the existing wrapper produces `ConnectionError("Failed to execute BQL query")`. Leave `PARTIAL_RESPONSE`/`RESPONSE` parsing and `idColumn` handling untouched. Verify: task 2.2 tests pass.
- [x] 2.2 Add BQL loop tests in `tests/test_core.py` with `ScriptedSession`: only-`TIMEOUT` stream raises `ConnectionError` with `stop_calls == 1` and recorded waits `[500] * 21`; only-`SESSION_STATUS` stream raises; only non-failure `REQUEST_STATUS` stream raises; `REQUEST_FAILURE` raises both as first event and after a partial (partial results not returned); partial-then-`RESPONSE` returns results unchanged. Verify: `pytest tests/test_core.py -k bql` passes, including pre-existing BQL tests unchanged.

## 3. Verification

- [x] 3.1 Run the full test suite (`pytest`) and confirm all tests pass, including `field_search` timeout tests and route tests, with no existing test modified. Verify: pytest exit code 0.
- [x] 3.2 Run `openspec validate bound-historical-bql-timeouts --type change` and confirm it passes with the delta spec at `specs/historical-bql-request-timeout/spec.md`. Verify: validate output reports the change valid.

## 4. Review follow-up: shared helper, diagnostics, coverage

- [x] 4.1 Extract a shared bounded-loop helper in `Bloomberg_API/blp1.py` used by `get_historical_data` and `get_bql_data` (per-method parsing callbacks returning parsed-result count per event). Distinct abort reasons for timeout bound, non-progress bound, and `REQUEST_FAILURE`; log the `REQUEST_FAILURE` message before aborting; a content-free `PARTIAL_RESPONSE` counts as non-progress and only result-yielding partials reset the counter. Keep wrapper `ConnectionError` messages and success-path parsing unchanged; leave `field_search` untouched. Verify: `uv run pyscn check --select complexity,deadcode,deps Bloomberg_API Handle_BB_API tests` passes with no threshold change in `pyproject.toml`.
- [x] 4.2 Add tests in `tests/test_core.py`: partial-resets-non-progress for historical and BQL (mirror `test_field_search_partial_response_resets_non_progress_count`); content-free-partial streams raise at the bound (both methods); BQL parity with historical — cumulative timeouts across partials, `RESPONSE` exactly at bound, later-call isolation after stop, stop-failure non-masking; abort-cause log assertions (distinct timeout / non-progress / failure records, failure message logged). Verify: `pytest tests/test_core.py -k "historical or bql"` passes.
- [x] 4.3 Run full gates: `pytest` (all pass), `ruff check`, `pyscn check` as in 4.1, and `openspec validate bound-historical-bql-timeouts --type change` valid. Verify: every gate exit code 0.

## 5. Review round 2 follow-up: format gate, log escaping, BQL log test

- [x] 5.1 Run `ruff format` on `Bloomberg_API/blp1.py` and `tests/test_core.py` (CI format deviations introduced by the helper extraction); change the `REQUEST_FAILURE` detail log line in `_consume_bounded_events` from `%s` to `%r` formatting; add `test_bql_request_failure_logs_failure_message` in `tests/test_core.py` mirroring the historical failure-logging test. Verify: `uv run ruff format --check .` clean.
- [x] 5.2 Re-run full gates including `ruff format --check` (task 4.3 ran `ruff check` lint only, which missed the format step): `pytest` all pass, `ruff check`, `ruff format --check`, `pyscn check` as in 4.1, `openspec validate bound-historical-bql-timeouts --type change` valid, PR checks green. Verify: every gate exit code 0.

## Workflow follow-up

- Sync delta specs to main specs (`openspec sync`) before archiving, per project archive guidance in `openspec/config.yaml`.
- Archive the change after implementation review; confirm issue #9 acceptance criteria and close the issue.
