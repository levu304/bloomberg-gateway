# Proposal

## Why

Core modules (`blp1.py`, `process.py`, `async_handler.py`, `stock_info_1.py`) are excluded from coverage, so the 70% floor measures only `app.py`/`utils.py`/`overrides.py` (81% of 436 statements). Event loops, session lifecycle, historical/BQL parsing, and stock-report filtering have no behavioral tests; refactors of the riskiest code land with no safety net (issue #11).

## What Changes

- Add behavioral characterization tests for `process.py`: `rec_events` PARTIAL/RESPONSE and timeout (>20) paths, `process_ref` element shapes, `elemValue` null/error/bool cases, and failure-message classification. Known dead SessionTerminated detection is pinned and cites issue #20.
- Add behavioral tests for `stock_info_1.py` (live module imported by `app.py`): MARKET_STATUS filtering, product-code prefixes, exact fields/tickers forwarded to `ApiBB`, and report assembly with fake fetchers. Ticker-set mismatch behavior cites issue #18.
- Add behavioral tests for `blp1.py`: `start()` success/idempotent/failure, `__del__` stop, historical-data loop and adjust-flag mapping, BQL result parsing, and service-open string returns. The `df=True` empty-frame path is pinned and cites issue #19; service-open strings cite issue #15.
- Add behavioral tests for `async_handler.py`: `_process_time` branches, tick/bar handler selection in `process_intra`, `startAsync` failure, and handler response parsing. The never-ending-handler path is pinned as-is.
- Add local scriptable fakes in the new test file (session event queue, element-tree builder, request recorder) instead of expanding the shared `conftest.py` fake.
- Shrink the coverage omit list in a staged ratchet: remove `process.py` and `stock_info_1.py` now; keep `blp1.py` and `async_handler.py` omitted until their loop tests are stable, with the exit criterion documented in the spec. Global floor stays 70%.
- No production behavior changes. Tests pin current observable behavior; bugs found are recorded against their existing issues (#15, #16, #18, #19, #20), not fixed here.

## Capabilities

### New Capabilities

None. No new durable system behavior is introduced.

### Modified Capabilities

- `quality-gates`: the coverage-surface requirement changes from excluding all `blpapi`-dependent modules to a staged ratchet — a `blpapi`-dependent module leaves the omit list in the change that adds its behavioral tests, and every remaining omit entry carries a documented reason and exit criterion. A new requirement adds behavioral-test coverage for core session/event logic.

## Impact

- New files: `tests/test_core.py` (or split per module).
- Modified: root `pyproject.toml` coverage omit list (shrinks by two entries, reason comment updated); `openspec/specs/quality-gates/spec.md` via delta sync at archive.
- Unchanged: production code, HTTP surface, CI workflow (existing `pytest --cov` gate picks up the expanded surface), `tests/conftest.py` fake.
- Stays omitted with documented reasons: `blp1.py`, `async_handler.py` (session-loop fakes not yet stable), `stock_info.py` (dead duplicate, issue #22), `script.py` (import-time session, issue #27), `test.py`.
- Non-goals: fixing pinned bugs (#15/#16/#19/#20), HTTP route argument-forwarding tests (issue #37), any `blpapi` stub changes.

## Workflow follow-up

- Run `openspec sync` before archiving, per project config.
