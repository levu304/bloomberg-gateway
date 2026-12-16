# Design

## Context

See proposal.md for motivation. Current state that shapes this design:

- Quality gates live in `.github/workflows/quality-gates.yml` (ruff check, ruff format --check, strict mypy, pytest --cov) on a Python 3.9 / 3.11 matrix, plus `.pre-commit-config.yaml` hooks that re-run mypy and pytest on every commit.
- All tool configuration already lives in the root `pyproject.toml` (`[tool.ruff]`, `[tool.mypy]`, `[tool.pytest]`, `[tool.coverage]`), and dependencies are managed with uv workspaces (`Bloomberg_API`, `Handle_BB_API`) and a root `dependency-groups.dev`.
- The coverage configuration already establishes the repository's ratchet pattern: modules on the omit list carry a documented reason and exit criterion, and leave the list when behavioral tests make that affordable. Legacy pyscn findings follow the same pattern instead of inventing a new one.
- Known legacy hotspots the scanner is expected to surface: `blp1.py` (820 lines, untested loop paths), `stock_info.py` (dead duplicate, issue #22), `script.py` (import-time `ApiBB()`, issue #27), `test.py` (manual `__main__` probe).
- pyscn is a Go binary using tree-sitter, distributed as a Python wheel (pipx/uv tool/uvx) and via Homebrew/Go installs. Recent wheels are Apple Silicon-only; Intel Mac installation uses `brew` or `go install`. License: MIT.

```
+-------------------------------------------------------------+
|  Developer machine                CI runner (ubuntu)        |
|                                                             |
|  uv sync --locked          uv sync --locked                 |
|       |                         |                           |
|       v                         v                           |
|  +-------------------+   +----------------------+           |
|  | pyscn check       |   | pyscn job (1x)       |           |
|  | (pre-commit hook) |   |  in quality-gates.yml|           |
|  +---------+---------+   +----------+-----------+           |
|            |                        |                       |
|            +-----------+------------+                       |
|                        v                                    |
|              +---------------------+    +----------------+  |
|              | .pyscn.toml or      |    | Bloomberg_API  |  |
|              | [tool.pyscn] config |    | Handle_BB_API  |  |
|              | thresholds+baseline |    | tests          |  |
|              +---------------------+    +----------------+  |
+-------------------------------------------------------------+
   Existing gates (ruff, mypy, pytest) unchanged alongside.
```

Lightweight C4-inspired container view. Boundaries: pyscn is an analysis tool, not a runtime dependency; it never ships in the application image. Assumptions: pyscn parses Python 3.9-targeted source independent of the interpreter running it (tree-sitter), and a Linux x86_64 wheel exists for the pinned version. Both are verified by the spike task before enforcement lands.

## Goals / Non-Goals

**Goals:**

- Add pyscn `check` with all default analyses to CI and the local gate, at spike-derived thresholds, with legacy findings baselined under the existing ratchet discipline.
- Keep the single-command-surface contract: local run uses the synced workspace environment, no floating downloads.

**Non-Goals:**

- Fixing findings (deleting `stock_info.py`, refactoring `blp1.py`); those are separate changes this gate will prioritize.
- The opt-in `di` (dependency-injection anti-pattern) analysis and the `pyscn-mcp` MCP server.
- Replacing or reconfiguring Ruff, mypy, pytest, coverage, or GitNexus.

## Decisions

### D1. Pinned dev dependency via uv, never `uvx ...@latest`

Add pyscn to the root `dependency-groups.dev` and lock it with `uv.lock`, matching every other gate tool. Local and CI runs then use `uv run pyscn ...` with no network beyond the synced environment, as the existing single-command-surface requirement demands.

Alternatives considered:

- `uvx pyscn@latest` in CI: floating version, network fetch per run, local/CI parity harder to guarantee. Rejected.
- `brew` / `go install`: developer-machine only, CI would diverge. Rejected for CI; documented fallback for Intel Macs where the wheel is unavailable.

Open verification (spike): the pinned version must install on the Python versions the matrix syncs. If the pinned pyscn requires Python >= 3.10, `uv sync --locked` on the 3.9 job must not break. Fallbacks, in order: pick the newest pinned version that supports 3.9; add a `python_version` marker so the 3.9 environment excludes pyscn and the dedicated pyscn job (D3) installs it with its own interpreter; last resort, run pyscn only in the dedicated job via `uv tool install pyscn==<pin>`.

### D2. Configuration in `[tool.pyscn]` in `pyproject.toml`

pyscn supports `[tool.pyscn]` in `pyproject.toml` as an alternative to `.pyscn.toml`. Keeping config beside `[tool.ruff]` / `[tool.mypy]` / `[tool.coverage]` preserves the one-config-file convention, and baseline entries with reasons/exit criteria sit next to the coverage omit list they mirror.

Alternative: a committed `.pyscn.toml` generated by `pyscn init`. Rejected unless the spike shows `[tool.pyscn]` cannot express the needed thresholds/exclusions for the pinned version; then `.pyscn.toml` becomes the config and the reason is recorded here via an openspec update.

### D3. Dedicated single-run CI job, plus pre-commit hook

Static analysis result does not depend on the matrix interpreter, so pyscn runs once in its own job in `quality-gates.yml` (ubuntu-latest, synced environment) instead of twice in the 3.9/3.11 matrix. A failure fails the workflow. This also isolates the D1 Python-floor risk from the version matrix.

Locally, pyscn joins the documented gate command and the pre-commit local hooks (following the existing mypy/pytest `language: system` + `always_run` pattern). If the spike measures a runtime that makes commit-time checks impractical (working threshold: >60s on this codebase), the hook entry is dropped and the `Commits run the gate locally` delta is narrowed in the same change before merge; CI enforcement is unaffected.

### D4. Gated analyses on; `di` off; clones/class-design reported only

`pyscn check` runs with complexity, dead code, and dependencies as failing analyses (exact `--select` names confirmed against the pinned version's `--help` during the spike). Clones and class design (cbo/lcom) are reported only: in pyscn 1.33.4 `check` cannot select cbo/lcom/hotspots and reports clones as warning-only, so those analyses run under `pyscn analyze` for local investigation (see Spike Results). The opt-in `di` analysis stays off: this codebase wires the Flask app and Bloomberg session by hand, so DI anti-pattern findings are expected noise until the pattern is adopted deliberately.

Alternative: start with complexity + dead code only (selective gate). Rejected by the chosen direction (full gate); the baseline mechanism (D5) is what makes full enforcement survivable on legacy code, not a reduced select list.

### D5. Spike-derived thresholds with an explicit baseline, mirroring the coverage ratchet

Sequence is measurement before enforcement:

1. Spike: `pyscn analyze --json` over all first-party code; record per-analysis counts, worst offenders, runtime, and installability per D1.
2. Set thresholds from that data (e.g. `max_complexity`), defaulting to pyscn's own defaults only where the spike shows they already pass.
3. Baseline every pre-existing violation that cannot be fixed inside this change as a named exclusion (module + analysis) with reason and exit criterion in the config, exactly like coverage omit entries. Expected first entries, pending spike data: `stock_info.py` (issue #22, exit: deletion), `test.py` (manual probe, exit: deletion), `script.py` (issue #27), complexity hotspots inside `blp1.py` (exit: refactor tracked separately).
4. If the pinned version supports a baseline file, prefer config exclusions anyway for consistency with the coverage pattern; a baseline file is acceptable only if exclusions cannot express a needed case.

The gate then fails on any finding beyond thresholds outside the baseline, including new findings of types legacy code still carries.

### D6. Reports are local artifacts, not CI artifacts

`pyscn analyze` HTML/JSON reports are for the spike and local investigation. CI runs `pyscn check` only (exit code + console output), keeping the workflow output contract identical to the existing steps and avoiding artifact-upload plumbing. JSON output (`--output -`) is used only by the spike task to count findings.

## Risks / Trade-offs

- [Pinned pyscn wheel requires Python > 3.9, breaking `uv sync --locked` on the 3.9 matrix job] → Spike verifies installability first; fallbacks in D1 (older pin, version marker, tool-install in the dedicated job only).
- [No Linux x86_64 wheel for the pinned version] → Spike verifies on ubuntu; fallback is `uv tool install` from sdist/Go if a wheel is absent, still pinned.
- [Day-one findings volume makes the gate red on `main`] → D5 order: spike, thresholds, baseline, then enforcement in the same change; nothing merges with a red gate.
- [False positives on decorator-registered Flask routes, dynamic Bloomberg dispatch, `__main__` probes] → Baseline entries with reasons; dead-code severity kept at the tool default unless spike data justifies raising it. GitNexus remains the authority for call-graph impact; pyscn dead-code findings are advisory evidence, deletions stay separate changes.
- [Overlap: pyscn dependency/community analysis vs GitNexus graph] → Accepted duplication. GitNexus needs a built index and answers impact questions; pyscn runs from source in CI with zero setup and catches import cycles at gate time. If they disagree, GitNexus wins for refactor safety, pyscn wins for gate pass/fail, and the discrepancy is a finding, not a silent override.
- [New single-vendor tool, fast-moving releases] → MIT license, pinned version, config in-repo; removal cost is deleting one dev dependency and one CI job. No runtime or data dependency is created.
- [Intel Mac developers cannot install the wheel] → The unconditional locked dev dependency makes `uv sync` fail for the whole dev group on macOS x86_64 (no matching wheel, no sdist), not only the pyscn invocation. Mitigation: platform marker excluding darwin/x86_64 from the dev dependency, plus documented `brew install pyscn` / `go install` fallback and pre-commit hook skip for local runs; CI and Apple Silicon are unaffected. Until the marker lands (task 5.1), Intel local parity with CI is broken, not merely best-effort.
- [Pre-commit runtime grows] → D3 working threshold; hook entry dropped if spike runtime exceeds it.

## Migration Plan

1. Spike (no committed enforcement): run pinned pyscn `analyze --json`, record counts/runtime/installability in the change's task notes; confirm `--select` names, `[tool.pyscn]` expressiveness, and Python 3.9 installability (D1/D2/D4 verifications).
2. Add pinned dev dependency + lockfile update; add `[tool.pyscn]` config with thresholds and baseline entries from spike data.
3. Add dedicated CI job and pre-commit hook (subject to D3 runtime check); update README local-gate documentation.
4. Verify: full local gate green, workflow green on both matrix versions plus the pyscn job, deliberate-violation check (temporary complex function / cycle) fails the gate, then reverts.

Rollback: remove the dev dependency, the pyscn config section, the CI job, and the hook entry. No production code, data, or deployment artifact depends on pyscn, so rollback is a pure tooling revert.

## Spike Results (2026-12-16, tasks 1.1-1.4)

- Pinned version: pyscn 1.33.4 (latest stable). `requires_python >=3.8`, so no D1 fallback branch was needed: isolated installs verified on Python 3.9.6 and 3.11.17, and `uv sync --locked --dry-run` resolves on both. Wheels: Linux x86_64/aarch64 (`manylinux_2_34`), macOS Apple Silicon only, Windows x64. Intel Mac fallback confirmed upstream: `brew install pyscn` or `go install`.
- `[tool.pyscn]` in `pyproject.toml` works in 1.33.4 (thresholds and `analysis.exclude_patterns` honored; unknown keys warn). D2 stands — no `.pyscn.toml` needed.
- `pyscn check` exit codes: 0 pass, 1 quality issues, 2 analysis failed. Check `--select` names: `complexity,deadcode,clones,deps,mockdata,di` (`di` stays off per D4).
- `pyscn analyze --json` over first-party code: ~0.2s warm (well under the D3 60s hook threshold). Dead code: 0 findings. Clones: 47 pairs. Max complexity 27 (`blp1.py` `get_historical_data`), then 24/16/15/14/12/11 across `blp1.py`/`async_handler.py`/`process.py` — 7 functions over the default max 10. CBO max 7 (medium), LCOM4 max 2. One dependency cycle, inside vendored `blpapi` `.pyi` stubs only.
- Tool limits found by the spike: `check` reports clones as informational only (never fails), and cannot select cbo/lcom/hotspots/communities (those are `analyze`-only). Gating clones/class-design on failure would need parsing `analyze --json` in CI — left as a follow-up; this change gates complexity/deadcode/deps and reports clones. Complexity has no per-module exclusion in config, so the legacy complexity baseline is a relaxed `max_complexity = 27` threshold with reason/exit criterion in `pyproject.toml`, not file exclusions.
- `stock_info.py`/`script.py`/`test.py` produced no pyscn findings in the spike, so they are not baselined exclusions; issues #22/#27 remain tracked outside this gate.

## Open Questions

- Exact `--select` identifier for each analysis in the pinned version (confirmed by `pyscn check --help` in the spike; does not change the spec, which names analyses behaviorally).
- Whether the pinned version offers a baseline file or SARIF output worth adopting later; config exclusions are sufficient for this change either way.
