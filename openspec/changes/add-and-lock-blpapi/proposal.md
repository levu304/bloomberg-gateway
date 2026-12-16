# Proposal

## Why

`blpapi` is the one dependency the workspace lockfile cannot verify: it is excluded from `uv.lock` and installed only in the Docker image by a separate `uv pip install` step pinned by a Dockerfile `ARG` (decision D5 of `bootstrap-quality-gates`). Every non-Docker environment (local dev, CI) therefore syncs an environment without `blpapi` and relies on a fake module plus vendored type stubs. Putting `blpapi` in the lockfile makes `uv sync --locked` reproduce the production environment everywhere, removes the second install path, and deletes the vendored-stub workaround. Bloomberg now publishes `blpapi` 3.26.11.1 wheels (requirements from Python >=3.10) on its public package index, and that version is already the production pin, so this change is a packaging reversal, not a version upgrade.

## What Changes

- **BREAKING** Add `blpapi==3.26.11.1` to `Bloomberg_API` dependencies, sourced from Bloomberg's package index (`https://blpapi.bloomberg.com/repository/releases/python/simple`) via an explicit uv index, and regenerate `uv.lock`. `uv sync --locked` now installs `blpapi` in every environment.
- Remove the Dockerfile `uv pip install blpapi` step and the `BLPAPI_VERSION` build argument. The Docker build installs `blpapi` solely from `uv.lock`.
- **BREAKING** Raise the workspace Python floor from >=3.9 to >=3.10 and cap support below 3.12 (`>=3.10,<3.12`) in both members (`Bloomberg_API`, `Handle_BB_API`), because `blpapi` 3.26.11.1 requires Python >=3.10 and uv universal resolution cannot lock it for 3.9, while the locked `pandas==1.5.3`/`aiohttp==3.8.4` wheels exist only for CPython 3.10/3.11 — a 3.12+ sync must fail at resolution, not fall back to sdist builds. Update ruff `target-version`, mypy `python_version`, and the CI matrix oldest version accordingly.
- Delete the vendored type stubs `Bloomberg_API/blpapi/*.pyi`; type checking resolves `blpapi` from the installed package (the wheel ships `py.typed` with inline annotations). Remove the now-obsolete `mypy_path` stub lookup and the pyscn exclusion for the vendored stubs.
- Update the `quality-gates` specification: test and type-check runs no longer require `blpapi` to be absent; they require the test-time fake (injected before any real import) and no live Bloomberg session. Dependency sync may fetch the `blpapi` wheel from Bloomberg's index; the gate run itself stays offline and terminal-free.

## Capabilities

### New Capabilities

None. The locking behavior is owned by the existing `quality-gates` capability, where dependency reproducibility and terminal-free verification already live.

### Modified Capabilities

- `quality-gates`: the "caught without a Bloomberg terminal" requirement changes from "without `blpapi` installed, using a committed type stub" to "with `blpapi` locked and installed from `uv.lock`, using the runtime fake and no live session"; a new requirement states that `blpapi` is version-pinned in the workspace lockfile and the Docker image installs it only from that lockfile.

## Impact

- Affected files: `Bloomberg_API/pyproject.toml`, `Handle_BB_API/pyproject.toml`, root `pyproject.toml` (ruff/mypy/pyscn config), `uv.lock`, `Bloomberg_API/Dockerfile`, `.github/workflows/quality-gates.yml` (matrix floor), `Bloomberg_API/blpapi/*.pyi` (deleted), `tests/conftest.py` docstring (fake rationale text; behavior unchanged).
- Limited application typing fixes only (amended after the strict-mypy spike): call sites that passed `str` where the installed `blpapi` types require `Name` now wrap arguments in `blpapi.Name(...)`, the two async event handlers return `None` per the real `Session` handler type, and one `CorrelationId` access guards `None`. Test fakes normalize `Name` arguments to `str`. No intended behavior change: same `blpapi` version (3.26.11.1), same Docker base (Debian 12, Python 3.11), same entrypoint, same field names.
- Review amendment (PR #54, OCR delegate review): the `Name` migration was incomplete on `Any`-typed receivers — bare `str` remained in the `blp1` historical/market loops and the async tick loop, with a second unguarded `CorrelationId` dereference in `blp1`. Tasks §6 complete the wrapping and guard, pin the `CorrelationId | None` branch with a test, and make the fakes assert `Name` instances instead of only normalizing them.
- Second review amendment (PR #54, commit `293c6f0` OCR delegate): tasks §7 pin the market-data None-correlation branch with a scripted-session test, state the `TICKER`-None contract in the spec delta, and tighten two test fakes (TickItem `Name` assertion, FakeRequest annotation). No production behavior change beyond the guard already shipped in `293c6f0`.
- Third review amendment (PR #54, commit `da0d6d4` OCR delegate): tasks §8 make the market-data test terminate via deterministic generator close instead of fake queue exhaustion. Test-only change; no behavior or contract change.
- Reverses decision D5 of the archived `bootstrap-quality-gates` change ("`blpapi` stays outside the lock, pinned in the Dockerfile"). This change supersedes it; the archived record stays as history.
- Known platform limits (unchanged from today's Docker pin, now inherited by the lock): `blpapi` 3.26.11.1 wheels exist only for linux x86_64, Windows amd64, and macOS arm64, and each wheel's native module targets one CPython minor (linux/Windows: 3.11, macOS: 3.13). Locking does not widen where the real package can be imported; see design.md.
