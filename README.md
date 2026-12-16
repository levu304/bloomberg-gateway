# Bloomberg Gateway

## Development (uv workspace)

Dependencies live in `pyproject.toml` per workspace member (`Bloomberg_API`,
`Handle_BB_API`) with one shared `uv.lock` at the repo root. There is no
`requirements.txt` anymore.

Install the workspace environment from the repo root:

```
uv sync
```

Run the service:

```
cd Bloomberg_API && uv run python app.py
```

`ENV` is optional and defaults to `development` when unset; no env file is
required. See `Bloomberg_API/.env.example` for the recognized values.

Add a dependency to a workspace member (this updates that member's
`pyproject.toml` and `uv.lock`):

```
uv add --package bloomberg-api <package>
```

`blpapi==3.26.11.1` is in the lock, sourced from Bloomberg's package index
via an explicit index in `Bloomberg_API/pyproject.toml`; `uv sync` (including
the Docker image build) installs it from `uv.lock`. Tests never import the
real package: `tests/conftest.py` injects a fake before any app import.

Supported Python: 3.10-3.11 (`requires-python = ">=3.10,<3.12"` in both member
`pyproject.toml` files; 3.11 verified locally and in the Docker image).
3.12+ needs a `.python-version` plus a re-lock (and pin bumps):
`pandas==1.5.3` and `aiohttp==3.8.4` have no wheels beyond 3.11, so
`uv sync` on 3.12/3.13 fails building them from sdist.

## Quality gates

Install the workspace environment (including the root dev dependency group)
from the repo root:

```
uv sync
```

Run the full local gate (ruff check, ruff format, strict mypy, pyscn,
pytest) — the same commands CI runs:

```
uv run pre-commit run --all-files
```

Or run each check individually:

```
uv run ruff check
uv run ruff format --check
uv run mypy Bloomberg_API Handle_BB_API tests
uv run pyscn check --select complexity,deadcode,deps Bloomberg_API Handle_BB_API tests
uv run pytest --cov
```

pyscn is pinned in the root dev dependency group (`pyscn==1.33.4`); its
thresholds and legacy baseline live in `[tool.pyscn]` in `pyproject.toml`.
The dependency carries a platform marker excluding macOS x86_64 (no PyPI
wheel exists for Intel Macs), so `uv sync` works there without pyscn.
On Intel Macs install the binary with `brew install pyscn` or
`go install github.com/ludo-technologies/pyscn/cmd/pyscn@v1.33.4`, run
`pyscn check` directly, and skip the hook with
`SKIP=pyscn uv run pre-commit run --all-files`.

Tests need no Bloomberg terminal: `tests/conftest.py` installs a fake
`blpapi` module and sets `ENV=test`. Coverage is measured only on the
terminal-independent surface (`app.py`, `utils.py`, `overrides.py`,
`Handle_BB_API/*`) with a 70% floor; see `[tool.coverage]` in the root
`pyproject.toml`.
