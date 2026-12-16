# Proposal

## Why

The existing quality gates (Ruff lint/format, strict mypy, pytest with a 70% coverage floor) measure style, types, and behavior, but not dead code, duplication, complexity, coupling, or dependency cycles. Known debt therefore has no automated signal: `stock_info.py` is an acknowledged dead duplicate of `stock_info_1.py` (issue #22), `blp1.py` is 820 lines with untested loop paths, and `script.py` / `test.py` carry import-time and manual-probe code that issues #27 and the coverage omit list already track by hand.

pyscn (ludo-technologies/pyscn, MIT) is a static Python code scanner built on Go and tree-sitter. It covers exactly the missing angles: dead code, Type 1–4 clone detection, cyclomatic/cognitive complexity, module/directory hotspots, architecture (circular imports, layer-rule presets, module communities), and class design (CBO coupling, LCOM4 cohesion). It ships a CI-oriented `check` command with thresholds and selectable analyses, plus `analyze` JSON/HTML reports.

## What Changes

- Add pyscn as a pinned dev dependency so the local gate runs with the workspace environment and no network beyond the already-synced environment, matching the existing quality-gates contract.
- Run a measurement spike before enforcing anything: `pyscn analyze --json` over `Bloomberg_API`, `Handle_BB_API`, and `tests` on the CI Python versions (3.9 and 3.11), recording per-analysis finding counts, runtime, and installability (including the Apple Silicon-only wheel constraint on Intel Macs). Thresholds and any baseline are set from this data, not assumed.
- Add `pyscn check` gating complexity, dead code, and dependencies, and reporting clones and class design via `analyze` only (pyscn 1.33.4 `check` cannot fail on them; see design.md Spike Results), to CI and the documented local gate command, once the spike baseline exists.
- Apply the repository's existing ratchet pattern (mirroring the coverage omit list): any module excluded from a check, or any threshold relaxed to accommodate legacy code, carries a documented reason and exit criterion in the configuration; the gate fails on new findings beyond the baseline.
- Extend the `quality-gates` capability spec with the new requirement(s): single local/CI command surface including pyscn, pinned version, and baseline/exclusion discipline.

Non-goals:

- Replacing Ruff, mypy, pytest/coverage, or GitNexus. pyscn performs no type checking and no behavioral testing, and GitNexus remains the code-graph source for impact analysis.
- Fixing every finding in this change. Refactors the gate surfaces (e.g. deleting `stock_info.py`, shrinking `blp1.py` hotspots) are tracked as their own changes; this change lands measurement, thresholds, and enforcement.
- Adopting the optional `pyscn-mcp` MCP server. Out of scope unless a later change asks for it.

## Capabilities

### New Capabilities

None. This change extends an existing capability rather than introducing a durable new one.

### Modified Capabilities

- `quality-gates`: adds pyscn static analysis (dead code, complexity, dependencies gated; clones and class design reported) to the gated checks, with pinned installation, spike-derived thresholds, and a documented baseline/ratchet discipline for legacy findings.

## Impact

- `pyproject.toml` and `uv.lock`: new pinned dev dependency; pyscn configuration in `[tool.pyscn]` or a committed `.pyscn.toml` (decided in design).
- `.github/workflows/quality-gates.yml`: new `pyscn check` step (placement in the 3.9/3.11 matrix vs a dedicated job decided in design from spike runtime data).
- `.pre-commit-config.yaml`: evaluate adding pyscn after runtime is measured; commit-time cost decides.
- Documentation: README local gate command updated to include the pyscn step.
- Risk: pyscn is a Go binary distributed as a Python wheel with recent versions Apple Silicon-only (Intel Mac installs need `brew` or `go install`); version must be pinned, never `@latest`, in CI. The unconditional dev dependency also breaks `uv sync` for the whole dev group on macOS x86_64; a platform marker is required (task 5.1).
