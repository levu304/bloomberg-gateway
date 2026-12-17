# Tasks

## 1. Interval/duration bounds in validation

- [x] 1.1 Add `MAX_INTERVAL_MINUTES = 1440` beside `MAX_DURATION_SECONDS` in `Bloomberg_API/overrides.py` and extend `validate_intraday_window` to reject `interval` outside `1..1440` and `duration` below `1` (keeping the `>2592000` rejection), with `ValueError` messages naming the parameter; verify unit tests for `validate_intraday_window` cover interval `0`/`1441`/bounds and duration `0`/negative/cap raise or pass as specified (`tests/test_units.py`).
- [x] 1.2 Confirm `/getBar` and `/getTick` need no handler change (`app.py` already calls `validate_intraday_window` inside the `try` and converts via `parse_int_param`); verify no other caller of `validate_intraday_window` changes behavior unexpectedly by running `tests/test_units.py` and `tests/test_routes.py`.

## 2. Route tests for bad and missing values

- [x] 2.1 Parametrize route tests over `/getBar` and `/getTick` for `interval=abc`, `interval=`, `duration=abc`, `interval=0`, `interval=1441`, `duration=0`, `duration=-3600`, asserting HTTP 400, the parameter named in the body, and no upstream call (existing `CountingApiBB` pattern in `tests/test_routes.py`); verify `.venv/bin/python -m pytest tests/test_routes.py -q` passes.
- [x] 2.2 Extend the route fake to capture kwargs and assert valid requests (`interval=5&duration=3600`, plus boundary `interval=1`/`1440`) reach the upstream method with `int` values, and requests without `interval`/`duration` still return 200; verify the same pytest command passes.

## 3. Full verification

- [x] 3.1 Run the full test suite (`.venv/bin/python -m pytest -q`) and `openspec validate --change "tighten-interval-duration-validation"`; both pass with no failures.
- [x] 3.2 Fix review findings on PR #58 (OCR delegate review): wrap E501 lines `Bloomberg_API/overrides.py:177` (103 chars) and `tests/test_routes.py:246` (101 chars); verify `ruff check Bloomberg_API Handle_BB_API tests` passes and CI `quality-gates` is green after push (formatting only, no behavior change).

## Workflow follow-up

- Archive the change after the project's review requirements are satisfied.
- Verify the archived result.
