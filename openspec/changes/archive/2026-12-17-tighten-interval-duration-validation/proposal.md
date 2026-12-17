# Proposal

## Why

GitHub issue #12: malformed `interval`/`duration` on `/getBar` and `/getTick` raised an uncaught `ValueError` before the `try` block, returning a Flask 500 HTML page instead of a JSON error. The original #30 change (bound-ticker-field-inputs) moved parsing behind `parse_int_param` inside the `try`, so non-numeric values now return HTTP 400 — but the ranges are still unchecked: `interval=0`, `interval=-5`, and `interval=99999` are forwarded to Bloomberg despite `blp1.py` documenting `interval` as 1–1440, and `duration=0`/`duration=-3600` are forwarded despite only the 2592000 upper cap being enforced. Route-level tests cover only `/getBar?interval=abc` and the `/getTick` duration cap.

## What Changes

- **BREAKING**: `interval` on `/getBar` and `/getTick` must be an integer in 1..1440. Values outside that range (`0`, negatives, `>1440`) are rejected with HTTP 400 before any Bloomberg call. Non-integer and empty values keep returning HTTP 400.
- **BREAKING**: `duration` on `/getBar` and `/getTick` must be an integer in 1..2592000. `0` and negative values are rejected with HTTP 400; the existing >2592000 rejection is unchanged.
- Range and integer validation live in `validate_intraday_window` (`Bloomberg_API/overrides.py`), the single helper both routes call; route handlers keep converting via `parse_int_param` and forwarding ints upstream.
- Route tests are parametrized over both routes for malformed, empty, out-of-range, and valid `interval`/`duration` values, including an assertion that valid values reach the upstream method as `int`. Unit tests cover the new bounds in `validate_intraday_window`/`parse_int_param` callers.
- `/getIndexBar` and `/getIndexTick` are explicitly out of scope: their `type=int` silent-default parsing is a separate issue. Missing `interval`/`duration` on `/getBar`/`/getTick` remains valid (upstream defaults apply).

## Capabilities

### New Capabilities

- None.

### Modified Capabilities

- `request-input-validation`: the "Intraday windows are bounded" requirement gains an interval range (1..1440) and a duration floor (≥1); malformed-integer rejection already required there is extended to explicit scenarios for both parameters on both routes.

## Impact

- `Bloomberg_API/overrides.py`: `validate_intraday_window` gains interval/duration bound checks (new `MAX_INTERVAL_MINUTES`-style constant next to `MAX_DURATION_SECONDS`); `parse_int_param` unchanged.
- `Bloomberg_API/app.py`: no handler change expected — both routes already call `validate_intraday_window` inside the `try` and convert with `parse_int_param`.
- `tests/test_routes.py`, `tests/test_units.py`: parametrized bad-value route cases for both routes, valid-int forwarding assertion, and unit coverage for the bounds.
- Compatibility: clients sending `interval` outside 1..1440 or `duration` ≤ 0 on `/getBar`/`/getTick` will receive HTTP 400 naming the parameter. No in-repo caller sends such values.
