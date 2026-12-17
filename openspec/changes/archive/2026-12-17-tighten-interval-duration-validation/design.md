# Design

## Context

See proposal.md for motivation (GitHub issue #12). Current state:

- `Bloomberg_API/app.py:159-170,191-202`: `/getBar` and `/getTick` call `validate_intraday_window(optional_params)` inside the `try`, then convert with `parse_int_param`; `ValueError` becomes HTTP 400 JSON. Malformed values are handled (fixed by bound-ticker-field-inputs, #30).
- `Bloomberg_API/overrides.py:168-187`: `validate_intraday_window` checks `interval` is parseable int (result discarded), `duration` parseable and `<= MAX_DURATION_SECONDS` (2592000), and the 30-day datetime range. No interval range, no duration floor.
- `Bloomberg_API/blp1.py` documents bar `interval` as `{int: 1 to 1440}` minutes. `async_handler.py` interprets `duration` as seconds via `timedelta(seconds=self.duration)`, so `duration<=0` produces an empty or inverted window.
- `interval` on `/getTick` is accepted by the allowlist and forwarded, then ignored by the tick path (see archived bound-ticker-field-inputs design D3).

Diagram style: lightweight C4-inspired ASCII, component level only (assumption: single Flask service, as in prior changes; context/container levels add no information for this change).

```
+------------------------------------------------------------------+
| Container: bloomberg-gateway Flask service                       |
|                                                                  |
|  HTTP client                                                     |
|      |                                                           |
|      v                                                           |
|  +---------------------------+   +-----------------------------+ |
|  | Routes (app.py)           |   | Validation (overrides.py)   | |
|  | /getBar   /getTick        |-->| parse + range bounds        | |
|  | try/except ValueError->400 |   | validate_intraday_window    | |
|  +---------------------------+   +-----------------------------+ |
|      | valid only                                              |
|      v                                                           |
|  +---------------------------+                                   |
|  | ApiBB (blp1.py)           |                                   |
|  | intraday calls            |                                   |
|  +---------------------------+                                   |
|      |                                                           |
+------|-----------------------------------------------------------+
       v
  Bloomberg terminal services (intraday)
```

## Goals / Non-Goals

**Goals:**

- Reject out-of-range `interval` (outside 1..1440) and `duration` (`<=0` or `>2592000`) on `/getBar` and `/getTick` with HTTP 400 naming the parameter, before any `ApiBB` call.
- Prove at route level, for both routes, that malformed/empty/out-of-range values are rejected and valid values are forwarded as `int`.
- Keep the change inside `overrides.py` validation; no handler restructure.

**Non-Goals:**

- `/getIndexBar` and `/getIndexTick`: their `type=int` silent-default parsing (`app.py:286,288,317`) is the same bug class but a separate issue; this change does not alter index-route behavior.
- Changing upstream defaults when `interval`/`duration` are absent, or the 30-day datetime-range rule.
- Fixing the redundant double parse (`validate_intraday_window` parses, handlers re-parse via `parse_int_param`). Harmless; not worth churn here.

## Decisions

### D1: Bounds in `validate_intraday_window`, constants in `overrides.py`

Add `MAX_INTERVAL_MINUTES = 1440` next to `MAX_DURATION_SECONDS`; in `validate_intraday_window`, check `1 <= interval <= 1440` and `1 <= duration <= MAX_DURATION_SECONDS`, raising `ValueError` messages naming the parameter (same style as the existing duration-cap message).

- Why: both routes already call this helper inside the `try`, so one edit covers both routes and inherits the HTTP 400 JSON mapping. Pure-function validators in `overrides.py` are already unit-tested (`tests/test_units.py`).
- Alternative rejected: bound checks duplicated in each handler in `app.py` — two places to drift, and duplicates the parse the helper already does.
- Alternative rejected: `request.args.get(..., type=int)` as the issue suggested — Flask returns the default (or `None`) on parse failure instead of raising, silently accepting `interval=abc`. The current `parse_int_param` approach is strictly better and already in place.

### D2: Same ranges on both routes, including `interval` on `/getTick`

- Why: spec symmetry ("Intraday windows are bounded" already covers both routes in one requirement); clients get one contract to learn. Tick ignoring `interval` downstream does not justify accepting nonsense values at the boundary.
- Alternative rejected: interval range only on `/getBar` — splits one requirement into per-route rules for a parameter the tick route already accepts and validates for integer-ness today.

### D3: Duration floor is 1 second

`duration=0` yields a zero-length window (`timedelta(seconds=0)`); negative durations invert start/end in `async_handler`. Neither has a legitimate use evidenced in code, docs, or tests, so both are HTTP 400. The 2592000 ceiling is unchanged.

## Risks / Trade-offs

- [BREAKING] A client sending `interval>1440` or `duration<=0` currently forwarded successfully (or failing downstream at Bloomberg) will now get HTTP 400 → Mitigation: none needed in-repo (no caller sends such values); Bloomberg documents max interval 1440, so rejected requests were never servable.
- [Snapshot risk] Route tests asserting current forwarding pass strings — none exist; valid-int forwarding is asserted by capturing kwargs in the fake.

## Migration Plan

Single deploy of `overrides.py` + tests; no data migration. Rollback: revert the `validate_intraday_window` bounds (range checks only); no handler or API-shape change to undo.
