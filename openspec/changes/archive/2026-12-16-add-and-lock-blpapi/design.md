# Design

## Context

Current state (verified): `Bloomberg_API/pyproject.toml` declares 11 pinned dependencies, none of them `blpapi`. The Dockerfile copies the root `uv.lock`, runs `uv sync --locked --no-dev --no-install-project`, then installs `blpapi==3.26.11.1` separately via `uv pip install --index-url https://blpapi.bloomberg.com/repository/releases/python/simple` under a `BLPAPI_VERSION` ARG. Type checking uses vendored stubs (`Bloomberg_API/blpapi/*.pyi`, reached via `mypy_path = "Bloomberg_API"`); tests inject a fake `blpapi` module in `tests/conftest.py` before importing the app. CI matrix is Python 3.9 + 3.11; both members declare `requires-python = ">=3.9"`.

Verified upstream facts (Bloomberg index, wheel inspection, 2026-12-16): `blpapi` is not on PyPI (404). Version 3.26.11.1 is the latest listed and equals the current Dockerfile pin. Its wheels are `py3-none` for manylinux2014_x86_64, win_amd64, win32, and macosx_11_0_arm64, with `Requires-Python: >=3.10`. Each wheel ships `py.typed` and inline-annotated `.py` modules but no `.pyi` files. Each wheel's native module targets one CPython minor: `ffiutils.cpython-311-x86_64-linux-gnu.so`, `ffiutils.cp311-win_amd64.pyd`, `ffiutils.cpython-313-darwin.so`; `import blpapi` loads `ffiutils` through `blpapi/internals.py`, so real import only works where the native module matches.

Lightweight C4-inspired deployment sketch (existing system, Mermaid):

```mermaid
flowchart LR
    subgraph Lock["Workspace lock (root)"]
        L["uv.lock<br/>blpapi == 3.26.11.1"]
        P["Bloomberg_API/pyproject.toml<br/>dep + explicit Bloomberg index"]
    end
    subgraph Sources["Upstream"]
        B["blpapi.bloomberg.com<br/>public simple index (no auth)"]
        PyPI["PyPI<br/>all other deps"]
    end
    subgraph Envs["Environments"]
        D["Docker image<br/>linux/amd64, Python 3.11"]
        CI["CI + local dev<br/>Python 3.10 / 3.11, tests use fake blpapi"]
    end
    P --> L
    L -->|"uv sync --locked"| D
    L -->|"uv sync --locked"| CI
    D --> B
    CI --> B
    CI --> PyPI
```

Boundaries and assumptions from the sketch:

- The lockfile is the single source of truth for `blpapi`; no environment installs it by any other path.
- The Bloomberg index is reachable unauthenticated (verified HTTP 200) but is contacted at sync/build time, not at gate-run time.
- Container boundaries (Docker, CI, dev) are unchanged; only the install path of one package changes.
- Assumption: upstream wheel availability (platforms, native-module CPython minors) is a fixed external constraint, not something this change can widen.

## Goals / Non-Goals

**Goals:**

- `uv lock` records `blpapi==3.26.11.1` with its Bloomberg-index source; `uv sync --locked` installs it in dev, CI, and Docker.
- One install path everywhere: delete the Dockerfile `uv pip install` step and `BLPAPI_VERSION` ARG.
- Workspace Python floor >=3.10 with a <3.12 ceiling, coherently across member `requires-python`, ruff, mypy, and the CI matrix.
- Type checking against the installed `blpapi` package; vendored stubs and their config baselines deleted.

**Non-Goals:**

- No `blpapi` version upgrade (3.26.11.1 is latest and already production).
- No application code changes and no production behavior change.
- No Python 3.12+ support modernization (pandas 1.5.3 pins predate 3.12; pin upgrades untouched). The `<3.12` ceiling in D4 only makes unsupported versions fail at resolution; it does not add 3.12+ support.
- No attempt to make real `blpapi` importable on macOS arm64 + Python 3.11 or other native-module-mismatched environments; upstream wheel limits, identical in kind to today's Docker-only availability.

## Decisions

### D1: Explicit Bloomberg index declared at the consuming member

Declare in `Bloomberg_API/pyproject.toml`: a `[[tool.uv.index]]` entry named e.g. `bloomberg` with `explicit = true`, plus `[tool.uv.sources] blpapi = { index = "bloomberg" }`, and add `blpapi==3.26.11.1` to its `dependencies`. The explicit index keeps every other package resolving from PyPI (per uv docs, `explicit = true` allows only packages named in `tool.uv.sources` to come from that index).

Alternatives considered: (a) Making the Bloomberg index the default index — rejected: it hosts only `blpapi`, and a default-index change would affect resolution of all packages. (b) `tool.uv.sources` with a direct URL — rejected: a URL source cannot be recorded/verified in the lockfile the same way and pins one wheel file, not the index metadata. (c) Declaring the index in the root `pyproject.toml` — viable fallback if uv workspace scoping requires it; the first implementation task verifies which placement `uv lock` honors, and the index declaration moves rather than duplicating.

### D2: Lock spike first; restrict resolution environments only if universal lock fails

`uv lock` resolves universally across platforms and Python versions. `blpapi` wheels exist for only three platform tuples, so plain locking may fail resolution for unsupported tuples (e.g. macOS x86_64, linux aarch64). The first implementation task is a spike: add the dependency, run `uv lock`, observe.

- If it resolves: done, no extra configuration.
- If it fails: add `tool.uv.required-environments` (or `tool.uv.environments`, per uv docs) to the workspace root `pyproject.toml` restricting required environments to `linux + x86_64`, `win32 + amd64`, `darwin + arm64` (exact marker syntax verified against current uv documentation at implementation time), then re-lock. This narrows lock resolution only; it does not change any supported environment, since `blpapi` cannot install where no wheel exists anyway.

Alternative rejected: an environment marker on the `blpapi` dependency (e.g. `python_version >= "3.10"` or platform markers). It makes locking pass by silently omitting `blpapi` in some environments that would then fail at import, and for Python it conflicts with the chosen floor raise (see D4).

### D3: Delete vendored stubs; mypy uses the installed typed package

The wheel ships `py.typed` with inline annotations (partial: e.g. 22 of 35 defs in `session.py` annotated), so mypy resolves `blpapi` from site-packages after sync. Delete `Bloomberg_API/blpapi/*.pyi` and remove the pyscn `exclude_patterns` entry for `Bloomberg_API/blpapi/**` together with its baseline comment (its exit criterion — stubs replaced by the installed package — is met).

Amendment after the implementation spike (205 errors against the installed package): `mypy_path = "Bloomberg_API"` is retained, but only for sibling bare imports (`import utils`, `from process import ...`), which it also served; with the stubs deleted it no longer supplies any `blpapi` types. The installed package's `__init__` re-exports (`Session`, `Event`, `Message`, ...) are not explicit under strict mypy's implicit-reexport rule, so a per-module override sets `no_implicit_reexport = false` for `blpapi` only. Remaining errors are real-type mismatches at call sites: `str` arguments where the API requires `Name`, handler return `bool` where `None` is required, and one `CorrelationId | None` dereference. Those call sites are fixed to the real types (see proposal Impact); test fakes normalize `Name` arguments with `str(...)`.

Post-implementation review amendment (PR #54, OCR delegate): strict mypy stayed green while bare `str` arguments remained on `Any`-typed receivers — the `blp1.py` historical loop (`getElementAsString("security")`, field-name loops), the `blp1.py` market-data loop (`msg.hasElement(fld)` / `getElement(fld)`), and the `async_handler.py` tick loop (`item.getElementAsString("type")`) — plus a second unguarded `CorrelationId` dereference at `blp1.py:538`. Completion is therefore verified by grep for bare-string element access and by fake assertions on argument type (tasks §6.1/6.3), not by mypy alone; the remaining call sites wrap arguments in `blpapi.Name(...)` (including `Name(field)`/`Name(fld)` variables) and guard the remaining `CorrelationId`.

Second post-implementation review amendment (commit `293c6f0`, OCR delegate): the §6.2 guard deliberately yields `TICKER` as `None` rather than skipping the tick (tasks §6.2), so consumers see a row with unknown ticker instead of a silently dropped tick. That contract was unstated and `get_market_data` had no test; the spec scenario and tasks §7 pin it. Alternative rejected: skip the message — reintroduces the silent drop §6.2 removed.

Verification gate: the full strict mypy run must pass against the installed package. Do not silently keep or restore the stubs: the modified requirement commits to types from the installed package.

### D4: Raise the floor to >=3.10 and cap below 3.12 everywhere the floor is stated

Both members: `requires-python = ">=3.10,<3.12"`. Root config: ruff `target-version = "py310"`, mypy `python_version = "3.10"`. CI: matrix oldest version 3.9 → 3.10 (newest stays 3.11). Grep for any other `3.9` pins (pre-commit config, docs) and update only floor statements.

Amendment after PR #54 review: an upper cap is added, reversing the original no-cap stance. The lock contains only cp310/cp311 wheels for `pandas==1.5.3` and `aiohttp==3.8.4`; without a cap, a 3.12+ sync falls back to sdist builds and fails obscurely instead of failing resolution, which contradicts the requirement that unsupported versions be rejected by the floor declaration. Pin upgrades for 3.12+ support remain out of scope (see Non-Goals).

Alternative rejected: keep >=3.9 with a marker on the dependency — see D2; it also leaves type checking and ruff targeting a version the locked `blpapi` cannot support.

### D5: Tests unchanged in behavior; fake still injected before import

`tests/conftest.py` inserts the fake `blpapi` into `sys.modules` before the app modules are imported, so the now-installed real package is never imported by tests and no session is contacted. Only the module docstring rationale changes (real `blpapi` is now lockfile-installed for dev/Docker/CI sync; tests still must not import it). Coverage config is unaffected (`source` lists first-party dirs only; site-packages is outside the measured surface). The existing test asserting app import without the real `blpapi` stays as the regression guard for this ordering.

### D6: Dockerfile loses its second install step

Delete the `BLPAPI_VERSION` ARG and the `uv pip install ... blpapi` RUN block. The existing `uv sync --locked --no-dev --no-install-project` installs `blpapi` from the lockfile (linux x86_64 wheel, native module cp311 matching Debian 12's Python 3.11). `docker-compose.yaml` (`platform: linux/amd64`) is unchanged and matches the wheel. Build-time network access to `blpapi.bloomberg.com` is already required today, so no new build exposure.

## Risks / Trade-offs

- [Universal `uv lock` fails because `blpapi` has no wheels for some platform tuples] → D2 spike with the `tool.uv.required-environments` fallback; the fallback is config-only and does not change supported environments.
- [Real `blpapi` import fails on native-module-mismatched environments (macOS arm64 + 3.11 dev venvs, any 3.10 env) despite successful sync] → Accepted upstream constraint; those environments have no real `blpapi` today either (Docker-only). Mitigation is documentary: production path is proven by a Docker import smoke check in tasks; tests never import the real package.
- [Sync/build now depends on Bloomberg index availability in dev and CI, not only Docker] → The index is public and unauthenticated; exposure is the same class as the Docker build today. A sync outage blocks environment setup, never the gate run itself (which stays offline after sync, fake-based).
- [mypy strict fails against the installed partially-annotated `blpapi`] → D3 verification gate; branch is stop-and-amend-spec, not silent stub retention.
- [Lock regeneration churns unrelated pins] → `uv lock` without `--upgrade` reuses existing locked versions; review the `uv.lock` diff in the PR and confirm only the `blpapi` subtree changes materially.
- [`Any`-typed `blpapi` receivers (event/message iteration, dict-style access) mute strict mypy, so real-type mismatches survive a green gate] → D3 amendment; completion verified by grep for bare-string element access and by fake assertions on argument type (tasks §6).

## Migration Plan

Single PR, implementation order is the task list. Rollout is the merge itself: CI runs the new matrix (3.10/3.11), Docker build proves the locked install path. Rollback is a plain revert of the PR (dependency declaration, lockfile, Dockerfile step, floor statements, and vendored stubs all restore from git history); no data or runtime state is involved. The archived `bootstrap-quality-gates` design decision D5 remains as historical record and is superseded by this change's spec delta.
