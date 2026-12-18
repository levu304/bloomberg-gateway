# Proposal

## Why

LLM clients speak MCP, not this gateway's Flask GET routes, so Bloomberg data is inaccessible to them without hand-rolled HTTP calls per query. The upstream Bloomberg-MCP server (QmQsun fork) defines a useful 18-tool surface, but its singleton session, cache, and circuit breaker would discard this gateway's hardened session pooling, bounded timeouts, and input validation. Add an MCP facade over the existing `ApiBB` layer instead: same terminal calls, same guarantees, MCP-shaped surface.

## What Changes
- PR #87 review follow-up: honor the requested timezone for MCP tick windows, reject unsupported tick adjustments, and reject non-scalar reference and bulk overrides before leasing a session.
- PR #86 review follow-up: distinguish native intraday rejection from valid empty data, and propagate worker cancellation without returning data. No new API or capability.

- PR #85 review follow-up: confirm native intraday shutdown after startup failure and keep MCP request handling responsive during shutdown. No new API or capability.

- Add a new MCP server entrypoint in `Bloomberg_API` that registers tools delegating to the existing `ApiBB` methods through `session_pool` leases. No Flask route changes.
- Tier-1 tool surface mirroring upstream tool names/semantics (not vendored code): `bloomberg_get_reference_data`, `bloomberg_get_historical_data`, `bloomberg_get_bulk_data`, `bloomberg_get_intraday_bars`, `bloomberg_get_intraday_ticks`, `bloomberg_run_bql`, `bloomberg_search_fields`, `bloomberg_get_field_info`, `bloomberg_get_universe`.
- **BREAKING:** Transport is remote-only: the server serves MCP exclusively over `streamable-http` (no stdio), loopback by default, Bearer-key auth required for non-loopback bind. MCP clients connect by HTTP URL instead of launching a subprocess.
- Tool inputs validated with the existing `overrides.py` validators plus typed tool parameters; invalid input fails before any Bloomberg request is sent.
- Tool results returned as structured JSON by default, with opt-in markdown formatting and an explicit, visible truncation cap. Errors returned as structured tool errors, not the Flask routes' `jsonify(str)` bodies.
- All outstanding review findings are in scope: field-search service-open failures surface as connection/upstream tool errors instead of empty success; one shared index-member failure guard serves every by-index `ApiBB` operation; intraday execution is bounded and cleanup cannot mask results; markdown headers are escaped and truncation counts are accurate; 401 responses carry `WWW-Authenticate: Bearer`; non-loopback plaintext Bearer deployment gets a startup warning plus TLS-terminating-proxy guidance. Round 5 (PR #81): the intraday session bound covers a single call's ticker × event-type fan-out; the truncation notice is never cut and markdown columns come only from displayed rows; unexpected exceptions classify as generic connection/upstream tool errors; duplicate `Authorization` headers are rejected; loopback host classification normalizes case and bracketed IPv6; string length caps guard list elements and free-text parameters.
- PR #82 review follow-up: make bracketed IPv6 loopback binds work end to end, reject malformed MCP intraday time inputs before session construction, and raise a connection error on field-info service-open failure.
- Runtime settings documented in `Bloomberg_API/.env.example`: MCP host, port, API key, and markdown caps. No transport selector. Existing `ENV` resolution and session-pool defaults unchanged.
- Explicitly deferred (raises a follow-up change, not a silent omission): tier-2 upstream tools needing new `ApiBB` handlers or services (`//blp/tasvc` technical analysis, `//blp/instruments` security search, BEQS screening/dynamic screening, estimates/ownership/supply-chain detail, economic/earnings calendars), response caching, and circuit breaker.

- PR #84 review follow-up: retain MCP native intraday capacity when shutdown is unconfirmed, and reject reversed explicit intraday windows in MCP and Flask through shared validation.

## Capabilities

### New Capabilities

- `mcp-server`: MCP tool surface over the existing Bloomberg data layer — tool inventory and parameter contracts, reuse of pooled sessions and input validation, streamable HTTP and authentication, structured JSON/markdown output with visible truncation, and structured tool-error semantics.

### Modified Capabilities

None. Flask route code, `ENV` resolution, session-pool sizing, and every existing capability's requirements are unchanged except the shared-library failure surfacing recorded under Impact; the facade is a new consumer of the same `ApiBB`/`session_pool` boundary, in its own process with its own pool instance (the session-lifecycle spec already scopes pool defaults per serving process).

## Impact

- Code: new `Bloomberg_API/mcp_server.py` (entrypoint) plus tool/formatting module(s) in the same package; no changes to `app.py` routes or `blp1.py` call sites expected. Post-review hardening tightens the shared `overrides.py` list validator (blank elements rejected); Flask routes surface that through their existing `ValueError` handling — no route code changes, but blank query-list values that previously reached the terminal now fail validation first. The all-findings revision also changes shared `blp1.py` failure surfacing: `field_search` raises `ConnectionError` on service-open failure and all by-index operations share the `INDX_MEMBERS` failure guard — Flask routes already map `ConnectionError` to `jsonify(str(c))`, so no route code changes, but previously-empty or type-error outcomes become failure-string responses. Round-3 review (PR #79 OCR delegate review, PR closed unmerged) also tightens shared intraday failure surfacing: `get_intraday_data` raises `ConnectionError` when every per-request result failed (partial failures still return successful rows and log failures), and MCP intraday handlers require at least one event type via a new `required` option on the shared validator (Flask validator default unchanged). Round-4 review (PR #80 OCR delegate review, PR closed unmerged) also tightens the shared `INDX_MEMBERS` helper: missing, null, or empty member rows now raise `ConnectionError` instead of escaping as unclassified type errors or empty successes (Flask by-index routes already map `ConnectionError`); makes loopback DNS-rebinding protection explicit in server assembly for any loopback bind host; caps markdown output at `MCP_MAX_CHARS` including header and truncation notice; and names `field_ids` in field-id validation errors. Round-5 review (PR #81 OCR delegate review, PR closed unmerged) changes shared `blp1.py` `get_intraday_data`: per-request intraday fan-out is bounded to two live native sessions, so Flask intraday routes inherit the bound (slower large fan-outs, no route code change); shared validators add string length caps, so previously accepted over-length tickers/fields/expressions/search/override values now fail validation on both entrypoints.
- Dependencies: `mcp` and `pydantic` added to the `Bloomberg_API` workspace member (`uvicorn` serves the sole HTTP transport, already the upstream choice); `blpapi` sourcing and Python 3.10–3.11 pins unchanged.
- Config/docs: `.env.example` gains MCP settings; README gains MCP run/client-config notes.
- Tests: new fake-`blpapi` behavioral tests for tool dispatch, validation-before-send, lease release, error mapping, and truncation; terminal-independent surface coverage rules apply.
- Terminal: each MCP server process lazily holds its own session pool (default 2 slots), so enabling the facade increases simultaneous Bloomberg sessions on the host terminal; production data routes remain subject to the existing workflow-approval caveat in README.
