# Tasks

## 1. Local scriptable fakes

- [x] 1.1 Create `tests/test_core.py` with local fakes only (no `conftest.py` change): `ScriptedSession` (event queue for `nextEvent`/`tryNextEvent`, configurable `start`/`startAsync`/`openService`, sent-request capture), event/message fakes carrying scripted messages, an element-tree builder from nested dicts/lists (name/value/null/array), and `FakeRequest` recording `set`/`append` calls in order. Annotate all fakes for `mypy --strict`; verify `uv run mypy tests/test_core.py` passes and the existing suite still passes (`uv run pytest` — 48 tests, no new failures).

## 2. `process.py` behavioral tests and un-omit

- [x] 2.1 Add `rec_events` tests: PARTIAL then RESPONSE yields payloads from both and stops; more than 20 consecutive TIMEOUT events terminates receiving without hanging; non-response/non-timeout events are consumed and receiving continues. Verify the new tests pass under `uv run pytest tests/test_core.py -k rec_events`.
- [x] 2.2 Pin the dead SessionTerminated branch in `rec_events` with a test whose name/comment cites issue #20; verify the pin passes against current code and changes no production file.
- [x] 2.3 Add `process_ref` tests (no `securityData` yields nothing; scalar field; array field; null field element yields `None`), `elemValue` tests (null, `ValueError`, `np.bool_`, `Name` → `str`), and failure-classification tests (`checkFailures`/`processGenericMessage`/`processMiscEvents` strings for session terminated, startup failure, service open failure, slow-consumer, data loss). Verify `uv run pytest tests/test_core.py` passes.
- [x] 2.4 Remove `*/process.py` from `[tool.coverage.run] omit` in root `pyproject.toml` and update the omit comment; verify `uv run pytest --cov` passes at or above 70% on the expanded surface and reports `process.py` in the measured list.

## 3. `stock_info_1.py` behavioral tests and un-omit

- [x] 3.1 Add filtering tests: scripted field data with active equities, preliminary (`PRNA`) equities, null-status bonds, and other statuses yields exactly the qualifying instruments plus bonds; assert both returned lists. Verify `uv run pytest tests/test_core.py -k stock_filter` (or the chosen test names) passes.
- [x] 3.2 Add report tests with fake `api_bb` and fake fetchers: `fetch_bb_info` forwards the exact eight-field list and tickers; product-code prefixes (`E1V`/`FUE` → `ETF`, else `ST`); `prepare_info_df` concatenates instrument and bond IDs; generated records carry exchange, min-quantity, and company-name mapping. Pin ticker-set mismatch behavior with a comment citing issue #18. Verify `uv run pytest tests/test_core.py` passes.
- [x] 3.3 Remove `*/stock_info_1.py` from the omit list and update the omit comment; verify `uv run pytest --cov` passes at or above 70% with `stock_info_1.py` measured.

## 4. `blp1.py` behavioral tests (stays omitted)

- [x] 4.1 Add session-lifecycle tests using a scripted `blpapi.Session` factory patched at `blp1` module level: successful `start()` and idempotent second `start()`; `start()` returning `False` raises `ConnectionError` with diagnostic-event handling; `start()` raising raises `ConnectionError`; `__del__` calls `session.stop()`. Verify `uv run pytest tests/test_core.py -k blp1_start` passes.
- [x] 4.2 Add historical-data loop tests: missing tickers/fields raise `ValueError` before any request; service-open failure returns the failure string (pin citing issue #15); scripted PARTIAL/RESPONSE events produce rows with ticker, date, and stringified field values including the `getValueAsString` fallback; adjust modes (`all`, `dvd`, `split`, other) map to the recorded request elements; `df=True` returns the current empty DataFrame (pin citing issue #19). Verify `uv run pytest tests/test_core.py -k historical` passes.
- [x] 4.3 Add BQL tests: service-open failure returns the failure string (pin citing issue #15); scripted events with JSON-string `toPy()` payloads parse `results` values into title-cased columns and `idColumn` into `ID`; send/parse exception raises `ConnectionError`. Verify `uv run pytest tests/test_core.py -k bql` passes.
- [x] 4.4 Add `ApiBB` wrapper forwarding tests: each delegate (`get_field_data`, `get_bulk_data`, `get_historical_data`, `get_bql_data`, intraday wrappers) forwards exact tickers/fields/event-types to the underlying `BloombergApi` methods on a recording fake. Verify `uv run pytest tests/test_core.py -k apibb` passes.

## 5. `async_handler.py` behavioral tests (un-omitted: 67%, surface 80%)

- [x] 5.1 Add `_process_time` tests for both handlers: all four start/end combinations produce the documented start/end datetimes in the configured timezone. Verify `uv run pytest tests/test_core.py -k process_time` passes.
- [x] 5.2 Add `process_intra` tests with a Session fake whose `startAsync` synchronously drives `handler.processEvent`: tick type selects the tick handler and bar type the bar handler; `startAsync` returning `False` raises `ConnectionError`; scripted RESPONSE events return collected prices and call `session.stop()`. Verify `uv run pytest tests/test_core.py -k process_intra` passes.
- [x] 5.3 Pin the never-ending handler path: `asyncio.wait_for` with a short bound around `process_intra` returns collected prices (empty) after cancellation and calls `session.stop()`, with a comment citing the return-in-`finally` behavior. Verify the test passes deterministically on repeated runs (`uv run pytest tests/test_core.py -k process_intra` run twice).

## 6. Coverage ratchet documentation and projection

- [x] 6.1 Measure projected coverage for `blp1.py` and `async_handler.py` with an explicit coverage-config override run (omit disabled for those modules only); verify the run completes and record each module's percentage.
- [x] 6.2 Update the `[tool.coverage.run] omit` comment in root `pyproject.toml`: every remaining entry (`blp1.py`, `stock_info.py`, `script.py`, `test.py`) carries its reason and exit criterion, `async_handler.py` leaves the omit list (including it keeps the surface ≥70%), including the measured projections from 6.1 and issue references #22/#27. Verify `uv run pytest --cov` still passes at or above 70%.

## 7. Full gate integration

- [x] 7.1 Run the full local gate from the repo root: `uv run ruff check`, `uv run ruff format --check`, `uv run mypy Bloomberg_API Handle_BB_API tests` (strict CI form; bare `uv run mypy` has no target configured in `pyproject.toml`), `uv run pytest --cov`; verify all pass with no skips hiding the new tests.
- [x] 7.2 Verify no production behavior changed: `git diff --stat` shows changes only under `tests/` and root `pyproject.toml` (plus this change's OpenSpec artifacts); verify no file under `Bloomberg_API/` or `Handle_BB_API/` is modified.

## Workflow follow-up

- Run `openspec sync` before archiving, per project config.
- Archive the change after implementation and sync complete (separate workflow, on explicit request).
