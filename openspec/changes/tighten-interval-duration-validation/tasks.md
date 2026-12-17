# Tasks

## 1. Interval/duration bounds in validation

- [ ] 1.1 Add `MAX_INTERVAL_MINUTES = 1440` beside `MAX_DURATION_SECONDS` in `Bloomberg_API/overrides.py` and extend `validate_intraday_window` to reject `interval` outside `1..1440` and `duration` below `1` (keeping the `>2592000` rejection), with `ValueError` messages naming the parameter; verify unit tests for `validate_intraday_window` cover interval `0`/`1441`/bounds and duration `0`/negative/cap raise or pass as specified (`tests/test_units.py`).
- [ ] 1.2 Confirm `/getBar` and `/getTick` need no handler change (`app.py` already calls `validate_intraday_window` inside the `try` and converts via `parse_int_param`); verify no other caller of `validate_intraday_window` changes behavior unexpectedly by running `tests/test_units.py` and `tests/test_routes.py`.

## 2. Route tests for bad and missing values

- [ ] 2.1 Parametrize route tests over `/getBar` and `/getTick` for `interval=abc`, `interval=`, `duration=abc`, `interval=0`, `interval=1441`, `duration=0`, `duration=-3600`, asserting HTTP 400, the parameter named in the body, and no upstream call (existing `CountingApiBB` pattern in `tests/test_routes.py`); verify `.venv/bin/python -m pytest tests/test_routes.py -q` passes.
- [ ] 2.2 Extend the route fake to capture kwargs and assert valid requests (`interval=5&duration=3600`, plus boundary `interval=1`/`1440`) reach the upstream method with `int` values, and requests without `interval`/`duration` still return 200; verify the same pytest command passes.

## 3. Full verification

- [ ] 3.1 Run the full test suite (`.venv/bin/python -m pytest -q`) and `openspec validate --change "tighten-interval-duration-validation"`; both pass with no failures.

## Workflow follow-up

- Archive the change after the project's review requirements are satisfied.
- Verify the archived result.
