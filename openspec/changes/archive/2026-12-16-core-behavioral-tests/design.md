# Design

## Context

See `proposal.md` - Why. Current state, verified in source:

- Root `pyproject.toml` omits `blp1.py`, `process.py`, `async_handler.py`, `stock_info.py`, `stock_info_1.py`, `script.py`, `test.py` from coverage (`fail_under = 70`). Measured surface today: 436 statements, 81% covered (`app.py` 74%, `overrides.py`/`utils.py` 100%, `Handle_BB_API/*` 71-100%). 48 tests collected.
- `tests/conftest.py` installs a minimal fake `blpapi`: `FakeEvent.__iter__` yields nothing, `FakeSession.start()`/`startAsync()` return `False`, `FakeMessage.toPy()` returns `{}`. Route tests monkeypatch `app.ApiBB` with canned markers and assert bodies, not argument forwarding to real core code.
- `app.py` imports the live `stock_info_1` generator; `stock_info.py` is an unimported duplicate. `stock_info_1.py` imports only `aiohttp`/`pandas` — no `blpapi` import at all.
- `blp1.BloombergApi.__init__` builds a real `blpapi.Session` via the module-level `blpapi` name; methods then drive `session.nextEvent()` loops. `process_intra` (`async_handler.py`) loops on `handler.bEnd` with `await asyncio.sleep(0)` and returns from `finally`.
- Existing spec `quality-gates` requires excluding `blpapi`-dependent modules from the measured surface. This change modifies that requirement (see delta spec); it does not silently contradict it.
- ENV-missing import behavior is already covered by `test_imports.py` and the complete-but-unarchived `default-env-config` change. Not duplicated here.

Diagram assumptions (lightweight C4-inspired component view of the test container, following the `default-env-config` design precedent; context/container/deployment levels add nothing — one pytest process, no new runtime boundary):

```mermaid
flowchart LR
    subgraph pytest process
        TC["tests/test_core.py<br/>local scriptable fakes"]
        CF["tests/conftest.py fake blpapi<br/>unchanged"]
        PROC["process.py<br/>event receiving + shaping"]
        STK["stock_info_1.py<br/>filtering + report"]
        BLP["blp1.py<br/>historical / BQL / session start"]
        ASY["async_handler.py<br/>process_intra + handlers"]
        TC --> PROC
        TC --> STK
        TC --> BLP
        TC --> ASY
        CF --> BLP
    end
    COV["pytest --cov<br/>fail_under 70"] --> TC
```

## Goals / Non-Goals

**Goals:**

- Behavioral tests for the four live core modules that assert outputs and termination, driven by scripted fake sessions — no live terminal, no sleeps-for-timing.
- Omit list shrinks by `process.py` and `stock_info_1.py` in this change with the 70% global floor intact on the expanded surface.
- Every remaining omit entry keeps a documented reason and exit criterion; projected coverage for `blp1.py`/`async_handler.py` is measured and recorded.

**Non-Goals:**

- Any production code change, including fixes for pinned bugs (#15 service-open strings, #16 `__del__` lifecycle, #18 stock-report mismatch, #19 historical `df=True`, #20 dead SessionTerminated check).
- Expanding the shared `conftest.py` fake or the `blpapi.pyi` stub.
- HTTP route argument-forwarding tests (issue #37) and dead-module tests for `stock_info.py`/`script.py` (issues #22/#27).
- Per-module coverage floors or branch coverage.

## Decisions

### D1: Local scriptable fakes in the new test file; `conftest.py` unchanged

New tests define their own fakes beside the tests that use them:

- `ScriptedSession`: queue of `(event_type, messages)` events for `nextEvent`/`tryNextEvent`, configurable `start`/`startAsync`/`openService` results, and capture of sent requests.
- `FakeEvent`/`FakeMessage` carrying scripted messages; message `toPy()` returns a JSON string where BQL parsing is under test (see D5).
- Element-tree builder from nested dicts/lists with name, value, null, and array flags, covering `hasElement`/`getElement`/`values`/`elements`/`getValue`/`getValueAsString`/`isNull`/`name`.
- `FakeRequest` recording `set`/`append` calls in order, so adjust-flag mapping and field forwarding assert on recorded calls.

For `blp1.py` construction tests, monkeypatch the module-level `blpapi.Session` with a scripted factory; loop tests reuse the same factory so `__init__`, `start`, and `__del__` exercise one path. For `process_intra`, monkeypatch `async_handler.blpapi.Session` with a fake whose `startAsync` synchronously drives `handler.processEvent` with scripted events and returns `True` (failure variant returns `False`).

- Alternatives: expanding the shared `conftest.py` fake — one mega-fake serving route tests too, where scriptable queues risk changing existing route-test behavior; `unittest.mock.MagicMock` chains per test — opaque setups that encode call plumbing instead of observable outcomes; subclassing the conftest fakes — inherits empty-iterator behavior that fights scripting.

### D2: Characterization pins with issue references; no production fixes

Tests assert current observable behavior. Where current behavior contradicts the intended contract (dead SessionTerminated branch in `rec_events`, `get_historical_data(df=True)` returning empty, service-open failures returned as strings), the test name or comment cites the tracking issue (#20, #19, #15). The never-ending `process_intra` handler is pinned with `asyncio.wait_for` around a short timeout: cancellation enters `finally`, which returns collected prices and calls `session.stop()`.

- Alternatives: writing tests to intended contract and fixing bugs found — absorbs #15/#16/#19/#20 into a test change, colliding with their separate issues and review scopes; `pytest.mark.xfail` for bug pins — hides the current value, so a later fix passes silently without anyone removing the marker deliberately; skipping bug paths — leaves the riskiest branches exactly where they were.

### D3: Staged coverage ratchet with measured projection

Un-omit `process.py` (~90 statements), `stock_info_1.py` (~80), and `async_handler.py` (~150) in this change. Math on the current surface: expanded measured surface ≈ 600 statements; holding 70% needs only ~40% on the new modules, while their focused tests should exceed that. `blp1.py` (~400 statements incl. thin `ApiBB` delegates) gains tests now but stays omitted; implementation measures projected coverage for `blp1.py` and `async_handler.py` with an explicit coverage-config override run and records the numbers in `pyproject.toml` comments / PR description. Measured under the new tests: `async_handler.py` 67% (including it keeps the surface at 80%, so it leaves the omit list); `blp1.py` 47% (including it drops the surface to 69%, so it stays omitted). Exit criterion per module: inclusion keeps the expanded surface ≥70%, verified by that measurement, then a follow-up ratchet removes the entry.

- Alternatives: un-omitting all four at once — needs ~63% across ~680 new statements in one change, including wrapper delegates and intraday handlers, inviting line-chasing tests; lowering the global floor — weakens the gate for already-100% modules (`utils.py`, `overrides.py`) to accommodate the hardest ones; per-module floors — `fail_under` is global in coverage.py, and a second mechanism is scope the issue did not ask for.

### D4: Wrapper forwarding asserted at the `ApiBB` boundary, not HTTP

`ApiBB` delegate methods are tested by constructing `ApiBB` over a recording fake `BloombergApi` session factory and asserting exact tickers/fields/event-types received. HTTP-level forwarding stays with issue #37; `stock_info_1.fetch_bb_info` forwarding asserts the exact eight-field list.

- Alternatives: extending route tests here — duplicates #37's scope; skipping wrappers — leaves ~240 lines of `blp1.py` delegates unexercised and makes the D3 projection meaningless.

### D5: BQL fake returns a JSON string from `toPy()`

Current `get_bql_data` runs `json.loads(msg.toPy())`, so the fake message returns a JSON string encoding `results`/`idColumn`. The pin documents the contract the code assumes.

- Alternatives: returning a dict from the fake and letting the test pin the resulting `ConnectionError` — pins a crash caused by fake shape, not by behavior anyone chose; fixing `json.loads` handling here — production change, excluded by D2. Recorded risk below.

## Risks / Trade-offs

- [Fake element shapes drift from real `blpapi` payloads] → Fakes are built only from shapes the code's own branches read (`securityData`, `fieldData`, `date`, `results`); a live-terminal smoke check remains the only way to validate deeper shapes, and is out of scope for CI.
- [Real `Message.toPy()` returns a dict, so BQL may always fail in production] → D5 pin records the assumed string contract; verifying against real `blpapi` is an open question for a follow-up issue, not a silent assumption.
- [Characterization pins entrench bugs] → Each pin cites its issue (#15/#19/#20); fixing those issues must update the pin deliberately, which is the point of the pin.
- [`process_intra` cancellation pin is timing-sensitive] → Fake `startAsync` drives the handler synchronously to `bEnd`; the never-ending case cancels deterministically, no wall-clock sleeps beyond the `wait_for` bound.
- [Expanded surface drops below 70% mid-implementation] → D3 math leaves large headroom for the two un-omitted modules; if a module misses, its omit entry stays with the projected number documented, per spec.

## Migration Plan

1. Add local fakes + `process.py` tests; un-omit `process.py`; verify `pytest --cov` ≥70%.
2. Add `stock_info_1.py` tests; un-omit it; verify ≥70%.
3. Add `blp1.py` and `async_handler.py` tests (no omit change); measure projected coverage with override; record numbers.
4. Run full gate (`ruff check`, `ruff format --check`, `mypy --strict`, `pytest --cov`).
5. Rollback: revert new test file(s) and the two omit removals. No production code changes, so rollback cannot affect runtime behavior.

## Open Questions

- Does real `blpapi` `Message.toPy()` return a dict or a JSON string for BQL responses? Deferrable: the D5 pin records the assumption either way, and answering it needs a live terminal this change must not depend on.
- What projected coverage do `blp1.py`/`async_handler.py` reach under the new tests? Answered by measurement in step 3 of the migration plan; the follow-up ratchet change depends on the number, not on re-deciding scope.

## Workflow follow-up

- Run `openspec sync` before archiving, per project config.
