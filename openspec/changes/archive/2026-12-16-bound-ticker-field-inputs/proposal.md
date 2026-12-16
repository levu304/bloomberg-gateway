# Proposal

## Why

GitHub issue #6: `/getField`, `/getBulk`, `/getBar`, and `/getTick` accept unbounded `tickers`/`fields` lists and forward every remaining query parameter as a Bloomberg override (`Bloomberg_API/app.py:57`). Empty tickers silently expand to all VN index members (`Bloomberg_API/blp1.py:606`), so a single cheap request can trigger a full-market Bloomberg fetch and arbitrary override fieldIds, amplifying cost/latency and pinning server threads.

## What Changes

- **BREAKING**: Ticker, field, and event-type lists on `/getField`, `/getBulk`, `/getBar`, `/getTick` are capped (`tickers` <= 100, `fields` <= 100, `eventTypes` <= 10). Oversized lists are rejected with HTTP 400 before any Bloomberg call.
- **BREAKING**: Empty `tickers` returns HTTP 400 on those four routes. The silent fallback that expands empty tickers to VNINDEX/VHINDEX/VHUINDEX members in `ApiBB.get_field_data` is removed. Empty `fields` on `/getField` and `/getBulk` also returns HTTP 400.
- **BREAKING**: Remaining query parameters on those routes are allowlisted. Unknown override keys on `/getField`/`/getBulk` and unknown parameter names on `/getBar`/`/getTick` are rejected with HTTP 400; known keys continue to work.
- **BREAKING**: Validation failures on those four routes return HTTP 400 instead of the current HTTP 200 error-string responses. Malformed `interval`/`duration` values return HTTP 400 instead of raising an unhandled 500.
- Intraday request windows are bounded on `/getBar` and `/getTick`: `duration` <= 2592000 and, when both `start_datetime` and `end_datetime` are supplied, the range is <= 30 days.
- Tests cover the caps, the allowlist, empty-ticker rejection, and the no-Bloomberg-call-on-rejection behavior.

## Capabilities

### New Capabilities

- `request-input-validation`: Bounds and allowlists HTTP query inputs on the gateway's ticker-level routes — list-size caps, empty-list rejection, override/parameter allowlists, and intraday window limits — with HTTP 400 rejection before any Bloomberg call.

### Modified Capabilities

- None. The existing `quality-gates` capability requirements do not change; this change adds a new capability and must pass the existing gate.

## Impact

- `Bloomberg_API/app.py`: validation and HTTP 400 mapping on `/getField`, `/getBulk`, `/getBar`, `/getTick` only. All other routes keep current behavior, per the scoped decision for issue #6.
- `Bloomberg_API/blp1.py`: remove the empty-ticker index-member expansion in `ApiBB.get_field_data` (lines 606-613). Adjacent effect: `/getSedol` with empty tickers no longer expands to index members; it now surfaces the existing "Please provide tickers!" error.
- `Bloomberg_API/overrides.py`: allowlist and cap constants/validators derived from the existing `ELEM_KEYS`, `ELEM_VALS`, and `PRSV_COLS` tables, plus the one override fieldId evidenced in code/tests (`DVD_Start_Dt`).
- `tests/test_routes.py` and `tests/test_units.py`: new coverage for caps, allowlist, empty input, and window bounds.
- Compatibility: consumers sending more than 100 tickers/fields per request, undocumented override fieldIds, or relying on empty-ticker full-index expansion will receive HTTP 400 and must chunk requests or add their fieldIds to the allowlist.
