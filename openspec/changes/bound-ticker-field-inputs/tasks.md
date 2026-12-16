# Tasks

## 1. Validation core (`overrides.py`)

- [x] 1.1 Add cap constants (`MAX_TICKERS=100`, `MAX_FIELDS=100`, `MAX_EVENT_TYPES=10`, `MAX_DURATION_SECONDS=2592000`, `MAX_RANGE_DAYS=30`) and pure validator helpers in `Bloomberg_API/overrides.py`: list-size/empty checks for tickers, fields, eventTypes; RefData key allowlist derived from `ELEM_KEYS` keys+values, `PRSV_COLS`, and `DVD_Start_Dt`; intraday key allowlist (`start_datetime`, `end_datetime`, `interval`, `duration`, `tz`, `adjust` + element keys); `interval`/`duration` integer parsing and the 30-day `start_datetime`/`end_datetime` range check (`%Y-%m-%dT%H:%M:%S`, skipped when unparseable). Verify: helpers raise `ValueError` naming the offending input, and existing `proc_ovrds`/`proc_elms` behavior is unchanged (`uv run pytest tests/test_units.py -k ovrd` passes).
- [x] 1.2 Add unit tests in `tests/test_units.py` covering each helper: at-cap accepted, over-cap rejected, empty tickers/fields rejected, known keys (`DVD_Start_Dt`, `Per`) accepted, unknown key rejected, duration over cap rejected, malformed interval rejected, range over/under 30 days. Verify: `uv run pytest tests/test_units.py` passes with the new tests.

## 2. Route wiring and fallback removal

- [x] 2.1 Wire validation into `/getField`, `/getBulk`, `/getBar`, `/getTick` in `Bloomberg_API/app.py`: validate before invoking any `ApiBB` data method, return `jsonify(str(e)), 400` on validation failure, and move `interval`/`duration` int conversion into the validated path so malformed values return 400 instead of 500. Other routes unchanged. Verify: manual Flask test-client calls (or the tests in 2.3) show HTTP 400 with the upstream mock not called for oversized/empty/unknown-key requests, and HTTP 200 for valid requests.
- [x] 2.2 Remove the empty-ticker VNINDEX/VHINDEX/VHUINDEX expansion block in subclass `ApiBB.get_field_data` (`Bloomberg_API/blp1.py` lines 606-613) so the base-class "Please provide tickers!" error applies. Verify: `grep -n VNINDEX Bloomberg_API/blp1.py` shows no remaining expansion fallback in `get_field_data`, and `uv run pytest tests/test_routes.py` still passes.
- [x] 2.3 Add route tests in `tests/test_routes.py` (mocked `ApiBB` data methods, asserting not-called on rejection): 101 tickers rejected on `/getField`, empty tickers rejected with no member fetch, 101 fields rejected, 11 eventTypes rejected on `/getTick`, unknown override key rejected on `/getField` while `DVD_Start_Dt` and `Per` pass, unknown parameter rejected on `/getBar`, `duration=2592001` rejected, `interval=abc` rejected with 400, 60-day range rejected and 30-day range accepted. Verify: `uv run pytest tests/test_routes.py` passes.

## 3. Full-gate verification

- [x] 3.1 Run the repository quality gate from the root and confirm it passes end to end (ruff check, ruff format check, strict mypy, pytest with the 70% coverage floor on the terminal-independent surface). Verify: `uv run pre-commit run --all-files` exits 0.

## Workflow follow-up

- Archive the change after the project's review requirements are satisfied, per `openspec/config.yaml`: run OpenSpec Sync before archiving.
- Verify the archived result: `request-input-validation` appears under `openspec/specs/` with the new requirements, and issue #6 acceptance criteria are checked off.
