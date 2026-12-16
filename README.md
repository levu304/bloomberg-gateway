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
