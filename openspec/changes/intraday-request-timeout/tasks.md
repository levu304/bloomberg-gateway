# Tasks

## 1. Deadline and exit-path restructure (`Bloomberg_API/async_handler.py`)

- [x] 1.1 Add explicit `timeout` parameter (default 60.0s) to `process_intra`; reject non-positive values with `ValueError` before session start; ensure `timeout` is never forwarded to handler constructors
- [x] 1.2 Enforce monotonic deadline (`time.monotonic()`) in the poll loop; on expiry stop the session and raise `TimeoutError`
- [x] 1.3 Remove `return` from `finally` (session `stop()` only); raise `ConnectionError` when the handler recorded a terminal failure; return prices only on the `RESPONSE` path; let cancellation propagate

## 2. Fail-fast terminal states in handlers

- [x] 2.1 In both tick and bar handlers, record error state and set `bEnd` on `SessionStartupFailure`/`SessionTerminated` (`SESSION_STATUS`) and `ServiceOpenFailure` (`SERVICE_STATUS`)
- [x] 2.2 Check failure message type before correlation-id access so failure messages cannot raise `IndexError` and mask terminal state

## 3. Tests (`tests/test_core.py`)

- [x] 3.1 Replace pin `test_process_intra_never_ending_handler_returns_empty_after_cancel` with issue #7 regression: fake handler never reaches `RESPONSE`, short configured timeout raises `TimeoutError` within bound, session stopped
- [x] 3.2 Add cancellation test: fetch cancelled in progress propagates `CancelledError`, session stopped, no prices returned
- [x] 3.3 Add failure-path tests: `SessionStartupFailure`, `SessionTerminated`, and `ServiceOpenFailure` each raise `ConnectionError` promptly (not at deadline), session stopped
- [x] 3.4 Add `responseError` RESPONSE test: fetch terminates promptly returning collected prices, session stopped
- [x] 3.5 Confirm existing tick/bar success tests and `startAsync`-false `ConnectionError` test pass unchanged

## 4. Validation

- [x] 4.1 Run quality gate: `uv run ruff check`, `uv run ruff format --check`, `uv run mypy Bloomberg_API Handle_BB_API tests`, `uv run pytest --cov`
- [x] 4.2 Run `openspec validate "intraday-request-timeout" --type change --strict` and confirm all artifacts pass
- [x] 4.3 Resolve design Open Question: confirm 60s default against production intraday latency before merge; adjust the default constant if evidence warrants

## 5. PR #46 review follow-up

- [x] 5.1 Reject non-finite timeouts in `process_intra` before session creation, preserving non-positive rejection, the 60-second default, and HTTP behavior.
- [x] 5.2 Extend the invalid-timeout regression test to cover `NaN` and both infinities alongside zero and negative values. Assert `ValueError` and no session creation for each input; run the intraday regression tests.
