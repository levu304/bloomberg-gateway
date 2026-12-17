# Tasks

## 1. Spikes and dependencies

- [x] 1.1 Verify `FieldInfoRequest` element names against the installed `blpapi==3.26.11.1` package (examples/stubs/docs); record the verified request shape in the change notes — verification: spike notes list the exact request/element names to use, or a blocker is reported before any `field_info` code is written
- [x] 1.2 Verify the `mcp>=1.18,<2` surface for this design: FastMCP tool registration, `streamable_http_app()`/transport run API, and host-header protection defaults on non-loopback bind — verification: a minimal throwaway FastMCP server answers `tools/list` over streamable-http in a local run, and the findings are recorded in the change notes
- [x] 1.3 Add `mcp`, `pydantic`, and `uvicorn` to the `Bloomberg_API` workspace member (`uv add --package bloomberg-api ...`) and re-lock — verification: `uv sync` succeeds on Python 3.11 and `import mcp, pydantic, uvicorn` succeeds in the workspace env

## 2. Shared pool settings and `field_info` reader

- [x] 2.1 Extract the pool settings/factory resolution currently inline in `app.py` into one shared helper used by both `app.py` and the MCP entrypoint, with no Flask behavior change — verification: existing `tests/test_routes.py` and `tests/test_session_pool.py` pass unchanged
- [x] 2.2 Add `BloombergApi.field_info(field_ids)` in `blp1.py` following the existing sync-reader pattern (open `//blp/apiflds`, bounded event consumption, invalidate on terminal-failure/stall, collected rows preserved) — verification: new scripted fake-event tests cover success, request failure, and stall paths and pass without a live terminal

## 3. Tool handlers and validation

- [x] 3.1 Implement `mcp_tools.py` sync handlers (`bloomberg_get_reference_data`, `bloomberg_get_historical_data`, `bloomberg_get_bulk_data`, `bloomberg_run_bql`, `bloomberg_search_fields`, `bloomberg_get_field_info`) with Pydantic input models plus existing `overrides.py` validators, each materializing its result inside a pool lease and releasing before formatting — verification: tests assert correct `ApiBB` method dispatch, oversized tickers/unknown override keys rejected with no upstream call, and lease released before serialization (one-slot pool scenario)
- [x] 3.2 Implement intraday handlers (`bloomberg_get_intraday_bars`, `bloomberg_get_intraday_ticks`) mirroring the routes: transient `ApiBB`, awaited calls, `close()` in `finally`, `interval`/`duration` via `parse_int_param` + `validate_intraday_window` — verification: fake-async tests assert close-on-success-and-error and rejection of invalid windows before any send
- [x] 3.3 Implement `bloomberg_get_universe` as lease-for-members (`getIndexMembers`), release, then optional fresh-lease field lookup on members — verification: test with a fake pool proves no pooled wrapper is touched after release and members-only calls return the member list

## 4. Output formatting and error mapping

- [x] 4.1 Implement the result formatter: JSON passthrough by default (including `DataFrame`-to-records conversion), opt-in markdown table capped by `MCP_MAX_ROWS` (default 100) / `MCP_MAX_CHARS` (default 20000) with invalid values falling back to defaults — verification: unit tests cover small markdown, over-cap markdown with visible truncation notice and total count, and JSON fidelity
- [x] 4.2 Implement error classification at the tool boundary: `ValueError` → validation tool error naming the parameter, `ConnectionError` → connection tool error, known `"Failed to open //blp/..."` string returns → upstream tool error with no data rows — verification: tests cover each class including the pool-exhausted scenario (structured error, no request sent)

## 5. Server entrypoint, transport, auth, config, docs

- [x] 5.1 Implement `mcp_server.py`: FastMCP assembly registering exactly the nine tier-1 tools, stdio default transport, `MCP_TRANSPORT` env plus `--http`/`--stdio` CLI selection, `MCP_HOST`/`MCP_PORT` resolution with fallback to `127.0.0.1`/`8080` — verification: tests assert `tools/list` equals the nine tier-1 names and an invalid port falls back to the default
- [x] 5.2 Implement HTTP safety: Bearer middleware when `MCP_API_KEY` is set (constant-time compare, rejected requests never reach a tool), refusal to start on non-loopback bind without a key, loopback start without a key — verification: ASGI-level tests cover unauthenticated rejection, authenticated pass-through with a fake tool, non-loopback-no-key startup refusal, and loopback-no-key startup
- [x] 5.3 Document MCP settings in `Bloomberg_API/.env.example` (transport, host, port, key, format caps, defaults) and add README MCP run/client-configuration notes including the per-process session-count caveat — verification: the documented stdio launch command performs an MCP handshake against the test/fake environment as written

## 6. Integration verification

- [x] 6.1 Run the full quality gate — verification: `uv run ruff check`, `uv run ruff format --check`, `uv run mypy Bloomberg_API Handle_BB_API tests`, `uv run pyscn check --select complexity,deadcode,deps Bloomberg_API Handle_BB_API tests`, and `uv run pytest --cov` all pass, with the new modules in the measured coverage surface (or a documented omit reason per the quality-gates spec) and the 70% floor met
- [x] 6.2 Authorized-terminal spike (requires a licensed terminal; skip only with the reason recorded): call each tier-1 tool once through a real MCP client with Flask also running, and record latency plus simultaneous session counts — verification: results recorded in the change notes, or execution stops at the existing workflow-approval caveat with that outcome recorded instead of production claims

## Workflow follow-up

- Run OpenSpec Sync before archiving, per `openspec/config.yaml` archive guidance.
- Archive the change after implementation review requirements are satisfied, then verify the archived main spec for `mcp-server`.

## 7. Post-review fixes (PR #78 code review)

Fixes below are applied in the working tree and pending commit/push to the PR branch; this section records them so the archived change matches the shipped code.

- [x] 7.1 Byte-safe Bearer comparison in `mcp_server.py` (raw-bytes token vs encoded key) so malformed/non-ASCII `Authorization` values get a clean 401 — verification: ASGI-scope test with non-ASCII header bytes asserts 401 and no tool execution
- [x] 7.2 `ApiBB.getIndexMembers` converts a bulk-data failure string to `ConnectionError` so universe upstream failures classify as connection/upstream tool errors — verification: monkeypatched upstream-string test asserts `ConnectionError` carrying the failure text
- [x] 7.3 Shared `_validate_list` rejects blank elements for all list inputs — verification: blank-ticker handler test asserts validation tool error with no upstream call and no lease acquired
- [x] 7.4 Cap universe `indices` via new `validate_indices` in `overrides.py`, called before leasing — verification: oversized-indices test (101) asserts validation error naming `indices` with no upstream call
- [x] 7.5 Pre-validate historical dates in the handler (`fmt_dt`, errors naming `start_date`/`end_date`) before acquiring a lease — verification: invalid-date test asserts validation error, `acquire_count == 0`, no upstream call
- [x] 7.6 Thread the merged runtime config (dotenv + environment) from server wrappers into handlers/formatter so `MCP_MAX_ROWS`/`MCP_MAX_CHARS` in `.env.development` take effect — verification: `_finish` test with supplied caps asserts visible truncation at the configured row cap
- [x] 7.7 Non-empty docstring descriptions on all nine registered tools — verification: `tools/list` test asserts every tier-1 tool description is non-empty
- [x] 7.8 Re-run full quality gate after review fixes — verification: `ruff check`, `ruff format --check`, `mypy` (strict), `pyscn`, and `pytest --cov` all pass (362 tests, coverage floor met)
