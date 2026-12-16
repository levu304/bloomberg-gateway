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

`blpapi` is not in the lock; it is installed only inside the Docker image
(see `Bloomberg_API/Dockerfile`).

Supported Python: 3.9-3.11 (`requires-python = ">=3.9"` in both member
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

Run the full local gate (ruff check, ruff format, strict mypy, pytest) —
the same commands CI runs:

```
uv run pre-commit run --all-files
```

Or run each check individually:

```
uv run ruff check
uv run ruff format --check
uv run mypy Bloomberg_API Handle_BB_API tests
uv run pytest --cov
```

Tests need no Bloomberg terminal: `tests/conftest.py` installs a fake
`blpapi` module and sets `ENV=test`. Coverage is measured only on the
terminal-independent surface (`app.py`, `utils.py`, `overrides.py`,
`Handle_BB_API/*`) with a 70% floor; see `[tool.coverage]` in the root
`pyproject.toml`.
