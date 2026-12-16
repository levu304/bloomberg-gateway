# Design

## Context

See proposal.md for motivation (GitHub issue #6). Current state that shapes the approach:

- `Bloomberg_API/app.py` routes `/getField` (line 49), `/getBulk` (70), `/getBar` (132), `/getTick` (162) collect `request.args` into `optional_params` with no bounds and pass them as `**kwargs` to `ApiBB` methods. `ValueError` is caught and returned as `jsonify(str(e))` — HTTP 200. `interval`/`duration` int conversion on the intraday routes happens before the `try`, so malformed values raise an unhandled 500.
- `Bloomberg_API/blp1.py`: the base `ApiBB.get_field_data`/`get_bulk_data` already raise `ValueError` on empty tickers/fields, but the subclass `ApiBB.get_field_data` (line 593) intercepts empty tickers first and expands them to VNINDEX/VHINDEX/VHUINDEX members (lines 606-613). `proc_ovrds` in `overrides.py` forwards every kwarg that is not an element key or preserved key as a Bloomberg override `fieldId` — there is no allowlist.
- Index routes (`/getIndexField`, `/getIndexBulk`, `/getIndexBar`, `/getIndexTick`) call the **base-class** methods via `super()` with full index-member lists. Those lists legitimately exceed 100 tickers, so caps enforced in base `blp1.py` methods would break index routes.
- `async_handler.py` interprets `duration` as seconds (`timedelta(seconds=self.duration)`) for both bar and tick requests, despite a docstring calling bar duration "days".
- Tests: `tests/test_routes.py` exercises routes with a fake `blpapi` and mocked `ApiBB` methods; `tests/test_units.py` covers `overrides.py` pure functions.

Diagram style: lightweight C4-inspired ASCII, component level only (a single Flask service; context/container levels add no information here).

```
+------------------------------------------------------------------+
| Container: bloomberg-gateway Flask service                       |
|                                                                  |
|  HTTP client                                                     |
|      |                                                           |
|      v                                                           |
|  +---------------------------+   +-----------------------------+ |
|  | Routes (app.py)           |   | Validation (overrides.py)   | |
|  | /getField /getBulk        |-->| caps, allowlists, windows   | |
|  | /getBar   /getTick        |   | derived from ELEM/PRSV data | |
|  +---------------------------+   +-----------------------------+ |
|      | valid only                                              |
|      v                                                           |
|  +---------------------------+                                   |
|  | ApiBB (blp1.py)           |                                   |
|  | refdata + intraday calls  |                                   |
|  +---------------------------+                                   |
|      |                                                           |
+------|-----------------------------------------------------------+
       v
  Bloomberg terminal services (//blp/refdata, intraday)
```

## Goals / Non-Goals

**Goals:**

- Reject oversized, empty, or unknown-key inputs on the four named routes with HTTP 400 before any `ApiBB` data method runs.
- Remove the silent empty-ticker index expansion at its root in `blp1.py`.
- Derive the allowlist from the tables already in `overrides.py` (`ELEM_KEYS`, `ELEM_VALS`, `PRSV_COLS`) plus `DVD_Start_Dt`, the one override fieldId evidenced in code and tests.
- Keep the change inside the existing module layout (`app.py`, `blp1.py`, `overrides.py`) with no new files or dependencies.

**Non-Goals:**

- Validating the other routes (`/getSedol`, `/getHistorical`, `/getIndex*`). They keep current behavior, apart from `/getSedol` no longer expanding empty tickers as a side effect of removing the fallback.
- Allowlisting `eventTypes` values or `tickers`/`fields` values against a symbol/field catalogue. Only list sizes are bounded.
- Adding authentication, rate limiting, or concurrency controls. Issue #6 is about input bounds; thread pinning beyond request size is a separate change.
- Fixing the bar `duration` docstring/unit inconsistency, beyond using the seconds interpretation the code actually executes.

## Decisions

### D1: Validate at the route boundary, not in `ApiBB`

Validation runs in the four `app.py` handlers before the `ApiBB` data method is invoked, raising/returning HTTP 400 there. Constants and pure validator helpers live in `overrides.py` next to the tables they derive from.

- Why: HTTP 400 semantics belong to the HTTP layer. The base `blp1.py` methods receive full index-member lists from the index routes, so size caps there would break legitimate index fetches. Route-level checks also let tests assert "upstream not invoked" with the existing mocked `ApiBB` pattern.
- Alternative rejected: enforce caps in base `ApiBB.get_field_data`/`get_bulk_data`/`get_intraday_data`. Rejected because index routes bypass the subclass but call those base methods with >100 tickers by design.

### D2: Remove the subclass empty-ticker fallback in `blp1.py`

Delete the `if not tickers:` expansion block (lines 606-613) in subclass `ApiBB.get_field_data` so the base-class `ValueError("Please provide tickers!")` applies. Route validation (D1) turns that into HTTP 400 on `/getField`; `/getBulk` already relied on the base check.

- Why: leaving the fallback in place keeps a full-market fetch one internal call away from any present or future route that forgets to validate.
- Alternative rejected: keep the fallback and rely solely on route validation. Rejected: defense-in-depth failure, and the fallback is the vulnerability root named in the issue.

### D3: Allowlist derived from existing `overrides.py` tables

- RefData routes (`/getField`, `/getBulk`): allowed extra keys = `ELEM_KEYS` keys + `ELEM_KEYS` values + `PRSV_COLS` + `DVD_Start_Dt`.
- Intraday routes (`/getBar`, `/getTick`): allowed extra keys = `start_datetime`, `end_datetime`, `interval`, `duration`, `tz`, `adjust` + `ELEM_KEYS` keys/values, shared by both routes. `interval` on `/getTick` is currently forwarded into `process_intra` kwargs and ignored by the tick path; accepting it preserves current pass-through behavior.
- Unknown keys produce HTTP 400 naming the offending key.

- Why: these tables already define what the codebase itself handles; `DVD_Start_Dt` is the only free-form override fieldId with in-repo evidence (docstring example and `test_proc_ovrds_excludes_preserved_and_element_keys`).
- Alternatives rejected: pattern-based allowance (e.g. `*_Dt` suffixes) — fuzzier acceptance than the issue's "unknown override keys rejected"; denylist — same reason; harvesting production keys from logs — no log data in repo, and undecidable before implementation.

### D4: Fixed cap package, as constants

`MAX_TICKERS = 100`, `MAX_FIELDS = 100`, `MAX_EVENT_TYPES = 10`, `MAX_DURATION_SECONDS = 2592000` (30 days), `MAX_RANGE_DAYS = 30`, defined once in `overrides.py` (or the validation helper module section) and imported by `app.py`.

- Why: exact numbers make the spec testable; 100/100 keeps one personal-scale batch per cheap request (see proposal) while stopping full-market fan-out.
- Alternative rejected: environment-configurable caps. No config surface exists for route behavior today; adding one is speculative. Constants can be promoted to config later without spec changes to behavior shape.

### D5: HTTP 400 mapping scoped to the four routes

On the four routes, validation failures return `jsonify(str(e)), 400`, matching the existing error-body shape (`jsonify(str(e))`) with a corrected status. `interval`/`duration` parsing moves inside validation so malformed integers return 400 instead of an unhandled 500. Date-range check parses with the same `%Y-%m-%dT%H:%M:%S` format `async_handler.py` uses; if either value is unparseable, the range check is skipped and downstream handling is unchanged (the spec only bounds parseable ranges).

- Why: minimal diff to the error contract; other routes keep their current HTTP 200 error strings to avoid unscoped behavior changes.

### D6: Assumptions recorded

- `eventTypes` values are not allowlisted (size cap only); Bloomberg rejects bad values downstream as today.
- `duration` is treated as seconds, as `async_handler.py` executes it, on both bar and tick routes.
- Consumers passing undocumented override fieldIds will break with HTTP 400 until those fieldIds are added to the allowlist — accepted per issue acceptance criteria ("known keys still work").

## Risks / Trade-offs

- [Legitimate consumers send >100 tickers/fields or undocumented override fieldIds and break] -> BREAKING in proposal; error messages name the offending input; allowlist is a single table to extend. Mitigation before deploy: check consumer call patterns / access logs for batch sizes and override keys in use.
- [Sibling routes (`/getHistorical`, `/getIndex*`) remain unbounded] -> accepted scope decision (issue scope only); the same helper can be wired into those routes in a follow-up change without redesign.
- [Index routes still expand full member lists] -> inherent to their purpose; they remain a cost risk that input caps on `indices` cannot fix. Noted for a follow-up on index-route fan-out limits.
- [Users mistake the removal of empty-ticker expansion for a regression in `/getSedol`] -> called out in proposal Impact; `/getSedol` with empty tickers now returns the explicit "Please provide tickers!" error instead of silently fetching the whole market.

## Migration Plan

1. Land route validation (D1, D3, D4, D5) and the `blp1.py` fallback removal (D2) together — neither half alone satisfies the acceptance criteria.
2. Deploy as a normal service restart; no data migration, no schema change, no new dependency.
3. Rollback: revert the change commit(s). No persistent state is written by request validation, so rollback is stateless.
4. Post-deploy check: watch for HTTP 400 spikes on the four routes naming `tickers`, `fields`, or an unknown key; each spike identifies a consumer that needs chunking or an allowlist addition.

## Open Questions

- Which override fieldIds do production consumers pass today beyond `DVD_Start_Dt`? Deferrable: the spec's allowlist is codebase-derived by decision; a pre-deploy log check (see Risks) can extend the table without changing specs or approach.
