# Tasks

## 1. Spike: measure before enforcing

- [x] 1.1 Pick the pinned pyscn version (latest stable at spike time). Record its Python version support and wheel availability for Linux x86_64 (CI) and macOS Apple Silicon; note the Intel Mac fallback (`brew` / `go install`).
- [x] 1.2 Verify the pinned version installs under Python 3.9 and 3.11 (`uv sync` compatibility). If it requires Python >= 3.10, apply the D1 fallback order in design.md (older pin, `python_version` marker, or tool-install in the dedicated CI job only) and record which branch was taken.
- [x] 1.3 Run `pyscn analyze --json` over `Bloomberg_API`, `Handle_BB_API`, and `tests`. Record per-analysis finding counts, worst offenders (expected: `blp1.py` complexity/coupling, `stock_info.py` dead code/clones), and wall-clock runtime. Put the numbers in the PR description.
- [x] 1.4 Confirm against the pinned version: exact `--select` names for every default analysis (complexity, dead code, clones, dependencies, class design, hotspots), exit-code behavior of `pyscn check`, and that `[tool.pyscn]` in `pyproject.toml` can express the needed thresholds and exclusions. If `[tool.pyscn]` cannot, stop and update design.md (D2) to a committed `.pyscn.toml` before continuing.

## 2. Dependency and configuration

- [x] 2.1 Add the pinned pyscn version to the root `dependency-groups.dev` in `pyproject.toml` and update `uv.lock`. Verify `uv sync --locked` succeeds on Python 3.9 and 3.11 (or per the D1 fallback branch from task 1.2).
- [x] 2.2 Add `[tool.pyscn]` configuration: all default analyses enabled, opt-in `di` analysis off, thresholds set from spike data (task 1.3), keeping pyscn defaults only where the spike shows they already pass.
- [x] 2.3 Baseline every pre-existing violation the spike confirms cannot be fixed in this change, as config exclusions that each carry a reason and exit criterion — expected entries: `stock_info.py` dead duplicate (issue #22, exit: deletion), `test.py` manual probe (exit: deletion), `script.py` import-time session (issue #27), `blp1.py` complexity hotspots (exit: separate refactor change). No exclusion without reason and exit criterion.
- [x] 2.4 Run `uv run pyscn check` over all first-party code locally and confirm it passes with the configured thresholds and baseline.

## 3. CI and local wiring

- [x] 3.1 Add a dedicated pyscn job to `.github/workflows/quality-gates.yml` (runs once, not per matrix version): synced workspace environment, `uv run pyscn check` over `Bloomberg_API`, `Handle_BB_API`, `tests`; a failure fails the workflow. Match existing `permissions`/`concurrency` conventions.
- [x] 3.2 Add a local pre-commit hook for pyscn following the existing mypy/pytest pattern (`language: system`, `always_run: true`), only if spike runtime (task 1.3) is at most ~60s. If it is slower, skip the hook and narrow the modified `Commits run the gate locally` requirement in the delta spec via `openspec update` in the same change.
- [x] 3.3 Update the README local gate documentation to include the pyscn step, and document the Intel Mac install fallback (`brew` / `go install`) next to it.

## 4. Verification

- [x] 4.1 Run the full local gate: `ruff check`, `ruff format --check`, strict `mypy`, `pyscn check`, and `pytest --cov`; all pass.
- [x] 4.2 Negative check: temporarily add a function exceeding the configured max complexity and confirm `pyscn check` fails naming it; revert. Temporarily introduce a circular import between first-party modules and confirm `pyscn check` fails reporting the cycle; revert. Ensure no temporary files remain.
- [x] 4.3 Confirm scope: `git diff` shows no production-code changes under `Bloomberg_API` or `Handle_BB_API`, and no floating-version install (`@latest`, unpinned `uvx`/`pipx`) anywhere in CI or hook configuration.
- [x] 4.4 Run `openspec validate --change add-pyscn-quality-gate` and `openspec status --change add-pyscn-quality-gate --json`; validation passes and all artifacts report `done`.

## 5. Review fixes (PR #49 code review, 2026-12-16)

- [x] 5.1 Add platform marker to pyscn dev dependency excluding macOS x86_64; relock `uv.lock`; document Intel hook skip + brew fallback in README. Verify resolution for x86_64-apple-darwin succeeds without pyscn.
- [x] 5.2 Remove `clones` from `--select` in CI job, pre-commit hook, README (or annotate informational); fix pyproject comment calling clones part of failing gate.
- [x] 5.3 Annotate `[tool.pyscn.cbo]`/`[lcom]` sections analyze-only, not gated.
- [x] 5.4 Narrow `exclude_patterns` `**/blpapi/**` to `Bloomberg_API/blpapi/**`.
- [x] 5.5 File follow-up issue: refactor complexity hotspots to ≤10, then restore `max_complexity = 10`; link from pyproject baseline comment. Attach osv-audit note for pyscn binary wheel. (Filed as issue #50.)
