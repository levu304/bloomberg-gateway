# Design

## Context

See proposal.md for motivation. Current state, verified in code:

- `Bloomberg_API/app.py` — Flask routes; creates the process pool at module level (`SessionPool(_create_pooled_api, size=_pool_size, wait_seconds=_pool_wait_seconds)`, env `BLOOMBERG_SYNC_POOL_SIZE`/`BLOOMBERG_SYNC_POOL_WAIT_SECONDS`, defaults 2 / 1s). Synchronous routes materialize results inside `with session_pool.acquire() as api:` and release before `jsonify`.
- `Bloomberg_API/blp1.py` — `BloombergApi` holds one native session (services opened lazily: `//blp/refdata`, `//blp/apiflds`, `//blp/bqlsvc`, `//blp/mktdata`); `ApiBB` wrapper adds `start()` per call. Sync readers consume bounded events and invalidate on failure (session-lifecycle spec). No `FieldInfoRequest` reader exists; `field_search` uses `FieldSearchRequest` on `//blp/apiflds` with `returnFieldDocumentation=False`.
- `Bloomberg_API/overrides.py` — validators `validate_tickers`, `validate_fields`, `validate_event_types`, `validate_refdata_keys`, `validate_intraday_keys`, `validate_intraday_window`, `parse_int_param`.

PR #87 follow-up: resolve explicit MCP tick timestamps in the requested timezone before session construction, then pass timezone-aware endpoints to the native tick request path. Do not call `astimezone` on naive timestamps: that uses the server timezone as the source. Preserve one-sided duration rules and leave Flask and bar datetime behavior unchanged. Keep `adjust` recognizable on the MCP tick boundary to return a named validation error instead of silently ignoring it.

Validate reference and bulk override types in the shared validator before pool acquisition. Allow strings, booleans, integers, and finite floats; preserve the existing string length cap. Reject containers and null instead of coercing them to strings, which would hide caller errors. Flask query strings keep their current behavior.
- Intraday routes do NOT use the pool: they construct a transient `ApiBB()`, `await get_bar_data/get_tick_data`, and `close()` in `finally` (index variants release the membership lease first, then fan out on a transient wrapper).
- Tests inject a fake `blpapi` (`tests/conftest.py`, `ENV=test`); coverage is measured on the terminal-independent surface with a 70% floor.

Upstream Bloomberg-MCP (design reference only, no code vendored): FastMCP tools with Pydantic inputs, `response_format` markdown/JSON, transports stdio/streamable-http/sse, optional Bearer key on HTTP, singleton `BloombergSession`, TTL cache, circuit breaker.

Diagram style: lightweight C4-inspired ASCII (container + component only), matching archived designs in this repo. Assumption recorded: full C4 rigor and Mermaid format were not requested; diagrams below cover the boundary questions this change turns on.

### Container view

```text
+------------------+     MCP (streamable-http)     +---------------------------+
| LLM client       | ------------------------------------> | MCP server process (NEW)  |
| (IDE / agent)    | <------------------------------------ | Bloomberg_API/mcp_server.py |
+------------------+                                       +-------------+-------------+
                                                                       | in-process calls
+------------------+     GET routes (unchanged)                      v
| Flask clients    | ------------------> +------------------+   +---------------------------+
+------------------+                     | Flask process    |   | ApiBB + SessionPool       |
                                         | app.py (Waitress)|   | blp1.py / session_pool.py |
                                         +------------------+   +-------------+-------------+
                                                                              |
                                                                              v
                                                              Bloomberg Terminal via blpapi
                                                              localhost:8194 / host.docker.internal
```

### Component view (inside the MCP container)

```text
Transport (streamable-http + optional Bearer middleware)
    |
    v
Tool handlers (mcp_tools.py) -- typed inputs --> overrides.py validators
    |                                                    |
    | sync tools: pool lease -> ApiBB call -> release    | (reject before send)
    | intraday:   transient ApiBB -> await -> close()
    | universe:   lease for members, release, then optional field call
    v
Result formatter -- JSON (default) | markdown table (opt-in, capped, visible truncation)
    |
    v
Structured tool result / structured tool error (validation | connection | upstream)
```

## Goals / Non-Goals

**Goals:**

- Expose the nine tier-1 tools with upstream-compatible names and parameter meanings, delegated to existing `ApiBB` operations.
- Preserve every existing guarantee: pooled exclusive sync sessions, bounded reads/timeouts, validator bounds, lease-before-serialization.
- Keep Flask process and routes byte-for-byte behaviorally unchanged.

**Non-Goals:**

- Vendoring, forking, or running upstream Bloomberg-MCP code (including its singleton session, cache, and circuit breaker).
- Tier-2 tools (technical analysis `//blp/tasvc`, security search `//blp/instruments`, BEQS screening/dynamic screening, estimates, ownership, supply chain, calendars, saved screens) — follow-up change(s) with their own `ApiBB` handlers.
- Response caching and circuit breaking in v1.
- SSE and stdio transports; public/non-loopback deployment beyond the API-key gate and TLS-proxy guidance (D7).

## Decisions

### D1. Separate MCP entrypoint process, shared packages

New `Bloomberg_API/mcp_server.py` (server assembly, transport/auth selection, `main()`) and `Bloomberg_API/mcp_tools.py` (tool handlers + input models + formatter), sibling bare imports matching `app.py` style. Own `SessionPool` instance per MCP process, built with the same env names/defaults as Flask (settings resolution shared, not duplicated, so the two processes cannot drift).

Alternatives: HTTP hop from MCP tools to the Flask routes (rejected: double serialization, GET encoding of large params, inherits `jsonify(str)` 200-error bodies, extra failure surface); embedding MCP in the Flask process (rejected: lifecycle/port conflicts, Waitress threads vs MCP event loop); vendoring upstream (rejected in proposal: discards pool/timeout/validation hardening).

### D2. Handlers call `ApiBB` directly; sync under lease, intraday transient

Sync tools: `with pool.acquire() as api:` materialize the result, release, then format — same invariant as routes. Intraday tools mirror routes exactly: transient `ApiBB()`, `await`, `close()` in `finally`; the pool never covers intraday callback sessions. `bloomberg_get_universe`: lease only for `getIndexMembers`, release, then (if fields requested) a fresh lease for `get_field_data` on members — never fan out on a released pooled wrapper. Each registered tool function carries a docstring; FastMCP advertises it as the tool description, and tests assert every description is non-empty.

Blocking sync `blpapi` calls run off the MCP event-loop thread (worker thread) so a slow terminal call does not stall the MCP server; intraday handlers await natively. Post-review intraday hardening: concurrent intraday execution is bounded to two transient sessions at a time (matching the sync-pool default; excess calls wait instead of constructing more sessions), and `close()` failures are caught and logged so cleanup never masks returned data or the original classified error. The identical `close()`-in-`finally` pattern in Flask intraday routes is unchanged in this change. Post-review round 3: `BloombergApi.get_intraday_data` gathers per-request results with exceptions captured; it filters failed requests out only when at least one request succeeds (successful rows returned, failures logged). When every gathered result is an exception, it raises `ConnectionError` carrying the first failure instead of returning an empty list, so MCP intraday tools classify all-fail calls as connection errors and Flask intraday routes surface the same failure through their existing `ConnectionError` mapping.

Round 5: the bound is enforced on native transient sessions in shared `BloombergApi.get_intraday_data` (a semaphore around each `process_intra` task), so one call's ticker × event-type fan-out never creates more than two live native sessions; the MCP wrapper `_intraday_slot` bound stays as the tool-call gate. Shared `blp1` change: Flask intraday routes inherit the same session bound with no route code change (large fan-outs run slower, bounded).

PR #84 follow-up: replace unconditional MCP permit release with explicit cleanup outcomes at the native session boundary. Release only after confirmed shutdown or when startup is known not to have created a live session. Treat uncertain startup or shutdown as quarantined, following the existing pool's stop-confirmation policy. Log cleanup failures without replacing a result, original request error, or cancellation. Keep quarantine until process restart; if no capacity can return, wake waiters with a connection error and reject new work. Unconditional release favors availability but cannot enforce the live-session cap. Keep Flask's existing per-call session-limit policy and the separate MCP tool-call gate.

PR #85 CI follow-up: the Python 3.10 job logged unconfirmed shutdown but the test awaiting a cancelled task did not observe its custom exception attribute. The current admission handler directly awaits the native coroutine within the worker, so the failing test does not establish that production reused a permit. Still, make cleanup confirmation independent of exception identity: the native coroutine records its outcome in worker-owned state before cancellation escapes. The worker settles the acquired permit once after cleanup and propagates cancellation unchanged. Cancellation before acquiring a permit does not change capacity. Use explicit state rather than exception attributes or shielding: neither cross-task exception identity nor a detached cleanup task is needed. Keep Flask's per-call policy unchanged.

Check explicit timestamp ordering in the shared intraday validator before session work. Reject `end_datetime < start_datetime` on both entrypoints. Leave equal timestamps, one-sided defaults, and duration and range limits unchanged. Checking only in the native handler would start session work for invalid input.

PR #83 follow-up: two admitted MCP calls can each reach the per-call native limit, for four live sessions. Give the MCP server one two-permit native-session limiter shared by its bar and tick handlers. Pass it through the intraday call path to the fan-out in `BloombergApi.get_intraday_data`; each worker acquires before `process_intra` creates a session and releases after cleanup finishes. Cancellation must not release a permit before cleanup. Keep the MCP tool-call gate for transient `ApiBB` construction and the existing per-call limiter for Flask. Lowering the tool-call gate to one would also cap native sessions, but would serialize independent requests even when both could fit.

Alternative: pooled intraday (rejected: callback sessions in `async_handler.py` are per-fetch by design; pooling them changes the hazard model the lifecycle spec was written against).

PR #85 review follow-up: Enter cleanup scope immediately after constructing the native session, before calling `startAsync()`. A false return or exception triggers a stop attempt without replacing the startup failure. A failure before construction returns a session leaves no handle to stop.

Offload blocking `stop()` to a thread rather than stopping on the MCP event loop. Keep a strong reference to the cleanup task and shield it from caller cancellation. If cancellation interrupts the await, continue waiting for that same task, including on repeated cancellation. Record the outcome in worker-owned state, settle the permit once, and propagate cancellation or the original failure. Do not detach cleanup or settle on cancellation alone: either can return capacity while a native session remains live. Preserve Flask's per-call admission policy and existing error mapping. Check native thread compatibility using the installed SDK before enabling the offload.

### D3. Two-layer input validation

Pydantic models per tool (`str_strip_whitespace`, extra fields forbidden, documented fields with bounds expressed in the schema) for MCP-schema quality, then the existing `overrides.py` validators for the gateway's cap/allowlist/window rules (`interval`/`duration` via `parse_int_param` + `validate_intraday_window`). Validators remain the single source of bounds; schemas must not invent weaker limits. Unknown/extra parameters are rejected, never forwarded as overrides. Post-review hardening in the shared validator layer: `_validate_list` rejects blank elements for every list input (tickers, fields, event types, field ids — Flask routes surface the same `ValueError` through existing handling, no route code changes); universe `indices` are capped via a dedicated `validate_indices` reusing the ticker cap; historical dates are pre-parsed with `utils.fmt_dt` inside handler validation so an unparseable date fails before any lease is acquired and the error names `start_date`/`end_date`. Round 3: MCP intraday handlers require at least one event type. `validate_event_types` gains a `required` keyword (default unchanged for Flask routes); the MCP `_intraday` validation passes `required=True`, so an empty `eventTypes` list is a validation error naming `eventTypes` before any transient session is constructed. The shared validator remains the single source of bounds (D3). Round 4: field ids are validated through a dedicated `validate_field_ids` so oversized/blank errors name `field_ids`, not `fields`, keeping the error-parameter contract exact per tool parameter.

Round 5: shared validators add string length caps on list elements and free-text parameters (`expression`, `search`, override values), so oversized strings fail with a `ValueError` naming the parameter before any lease or request; Flask routes surface the same `ValueError` through their existing handling (previously accepted over-length inputs now fail validation on both entrypoints). The bounds live in the shared validators, keeping one source of truth.

Alternative: validators only, untyped parameters (rejected: poor MCP tool schemas hurt LLM callers, which is the point of the facade).

Round 6: validate each supplied intraday datetime against `YYYY-MM-DDTHH:MM:SS` and resolve each supplied `tz` using the same timezone rules as its handler before acquiring an intraday slot or constructing `ApiBB`. Name the failing parameter in the validation error. Validate each endpoint independently, including one-sided windows. Preserve existing window limits and Flask behavior; catching parse errors after session construction would misclassify client input.

### D4. JSON default, capped markdown opt-in

Default `response_format="json"`: rows passed through unchanged (list-of-dicts; `DataFrame` results converted to records). Opt-in `"markdown"`: table built from row keys, capped by `MCP_MAX_ROWS` (default 100) and `MCP_MAX_CHARS` (default 20000), env-overridable with fallback to defaults; over-cap output carries a visible truncation notice with the total row count. Formatting always happens after lease release. Caps resolve from the merged runtime configuration the server entrypoint already builds (dotenv file plus environment), passed into the handlers — not from the process environment alone — so `MCP_MAX_ROWS`/`MCP_MAX_CHARS` set in `.env.development` take effect like every other MCP setting. Post-review markdown fixes: header names escape pipes/newlines exactly like cell values, and character-cap truncation only includes rows that fit, so the truncation notice count equals the rows actually present. Round 4: the character budget is a hard bound on final output — header and truncation-notice length are reserved inside `MCP_MAX_CHARS`, so returned markdown never exceeds the configured cap.

Round 5: the truncation notice takes priority — the complete notice is reserved first, rows are dropped before the header, and the notice is never sliced; table columns are derived only from displayed rows. `MCP_MAX_CHARS` accepts only values at or above a documented safe floor (below-floor values fall back to the default) so the hard cap and a complete notice always coexist.

Alternative: upstream markdown default (rejected: lossy for programmatic clients; truncation must be opt-in-visible, JSON lossless).

### D5. No cache, no circuit breaker in v1

Upstream TTL cache (30s prices … 24h static) and breaker serve its singleton session; here they would layer stale-data semantics on top of pooled semantics with no spec coverage. Deferred to a follow-up change with its own stale/error contract.

Alternative: port `core/cache.py`/`circuit_breaker.py` (rejected for v1: undeclared staleness behavior, key design assumes its request-builder layer).

### D6. Transport: streamable-http only (remote)

**BREAKING:** `MCP_TRANSPORT` and the `--http`/`--stdio` CLI flags are removed. Every startup serves streamable-http via the pinned `mcp` package's ASGI app under `uvicorn` on `MCP_HOST` (default `127.0.0.1`) / `MCP_PORT` (default `8080`, invalid → default, no startup failure); clients connect to `http://<host>:<port>/mcp`. Pin floor `mcp>=1.18` (first with `streamable_http_app`) and targets `<2`, verified against the lock at implementation time.

Alternatives: stdio default with HTTP opt-in (rejected: remote/team LLM clients are the target audience, and two transport modes double the startup/test surface for one deployment shape); stdio-only (rejected: no remote access); SSE (rejected: superseded by streamable-http upstream).

### D7. HTTP authentication gate

When `MCP_API_KEY` is set, HTTP requests require `Authorization: Bearer <key>` (constant-time compare), enforced by ASGI middleware in front of the MCP app; rejected requests never reach tool execution. Non-loopback `MCP_HOST` with no key set refuses startup. Loopback without a key starts (local trust) and logs a warning. The constant-time comparison operates on raw bytes: header values are compared as received bytes, so malformed or non-ASCII tokens are a clean 401 rather than a `compare_digest` type error. Rejected responses carry `WWW-Authenticate: Bearer`. Non-loopback binds log a startup warning that the Bearer token and data traverse plaintext HTTP unless a TLS-terminating proxy fronts the server; deployment docs require such a proxy (or an equivalently trusted private network) for non-loopback exposure. Round 3: deployment docs recommend a long random key (at least 32 characters) and state that non-loopback deployments should rate-limit repeated rejected authentication attempts at the TLS proxy; the gateway process itself adds no authentication rate limiter in this change. Round 4: loopback binds pass explicit `TransportSecuritySettings` derived from the configured host (allowed hosts/origins matching the bind address). The SDK's automatic DNS-rebinding protection only covers exact `127.0.0.1`/`localhost`/`::1` hosts (verified against the installed `mcp` package), so a keyless bind on another loopback address such as `127.0.0.2` would otherwise serve without Host/Origin validation; deriving the settings from the bind host keeps the loopback-no-key mode safe for every loopback address without forbidding non-default bind hosts.

Round 5: duplicate `Authorization` headers are rejected as unauthenticated (ambiguous credentials fail closed regardless of header order); loopback host classification normalizes case and bracketed IPv6 forms before the loopback check and `TransportSecuritySettings` derivation, so `LOCALHOST` and `[::1]` count as loopback.

Alternative: rely on network isolation only (rejected: the gateway's Flask side is LAN-trusted by deployment convention, but MCP HTTP is a new, agent-facing surface; upstream's own middleware sets the precedent).

Round 6: normalize the configured host before binding, so `[::1]` reaches the listener as `::1`. Keep brackets in IPv6 HTTP Host and Origin allowlist entries. Classification-only normalization leaves the listener with an invalid bind host.

### D8. Error classification at the tool boundary

`ValueError` from validators/`ApiBB` guards → validation tool error naming the parameter. `ConnectionError` (pool exhausted, session failure) → connection tool error. Known `ApiBB` failure-string returns (`"Failed to open //blp/..."`) → upstream tool error, never data. Tool errors are MCP tool results with `isError`/error content, not exceptions escaping the handler and not Flask-style 200 bodies. Where a called `ApiBB` operation maps over another operation's result (index-member lookup maps over bulk-data rows), a failure string from the inner call is converted to `ConnectionError` at that boundary (`getIndexMembers`), so universe upstream failures classify instead of escaping as unclassified type errors. Round 4: the same helper also validates member row shape — rows missing the member-ticker value, null member values, and empty membership results raise `ConnectionError` at that boundary instead of escaping as `KeyError`/`TypeError` or returning empty successes; Flask by-index routes already map `ConnectionError`, so their outcomes change only from unclassified failures to classified failure strings. The same guard now lives in one shared index-member helper used by all four `INDX_MEMBERS` operations (`getIndexMembers` plus the three by-index readers), preserving each caller's downstream calls. `BloombergApi.field_search` raises `ConnectionError("Failed to open //blp/apiflds")` when `_open_service` fails instead of returning an empty list; the Flask `/getFieldSearch` route already maps `ConnectionError` to `jsonify(str(c))`, so only the outcome changes (classified failure instead of empty success).

Round 5: a catch-all at the tool boundary converts remaining unexpected exceptions into a generic connection/upstream tool error and logs the traceback server-side, never returning internal detail or leaving the SDK's generic error wrapper; `field_info` request construction moves inside its guarded `try` so malformed request elements classify as `ConnectionError`.

Alternative: surface raw exceptions (rejected: leaks stack/internal detail to clients, inconsistent shapes).

Round 6: `field_info` raises `ConnectionError` on service-open failure, matching `field_search`. Keep legacy failure-string handling for other operations. Clients still receive a classified tool error with no data.

### D9. `field_info` is the only new `ApiBB` operation

`bloomberg_get_field_info` needs field documentation, which `field_search` disables (`returnFieldDocumentation=False`). Add one method to `BloombergApi` following the existing reader pattern: open `//blp/apiflds`, send `FieldInfoRequest` for the requested field ids, consume via the same bounded-event/invalidate-on-failure discipline as neighboring readers, tests driven by scripted fake events. First implementation task is a spike verifying the `FieldInfoRequest` element names against the installed `blpapi==3.26.11.1` package (examples/stubs), before the tool is coded.

Round 5: request construction sits inside the guarded `try` so a malformed request element classifies as `ConnectionError` instead of escaping as a raw exception (see D8).

Alternative: approximate field-info from `field_search` matches (rejected: returns different data than the tool name promises; silent semantic drift).

## Risks / Trade-offs

- [Each MCP process adds its own pool (default 2 sessions) to the host terminal] → Reuse existing pool env vars so operators can size down (`BLOOMBERG_SYNC_POOL_SIZE=1`); README session-count caveat applies to both processes; re-measure session headroom on the authorized terminal before production enablement.
- [Blocking sync calls stall the MCP event loop] → Sync calls run on worker threads (D2); only intraday awaits on the loop.
- [`mcp` SDK streamable-http API changed across 1.8→1.18] → Pin `mcp>=1.18,<2`, lock, and verify `streamable_http_app`/`run(transport=...)` surface in the first implementation task before transport code is written.
- [HTTP transport exposes terminal data beyond LAN convention] → Loopback default, startup refusal for non-loopback without key, Bearer middleware (D7); remote-only transport removes the zero-network stdio fallback, so loopback HTTP is the local-development mode.
- [`FieldInfoRequest` shape unverified against blpapi 3.26] → Spike task gates the tool; fake-event tests pin reader behavior regardless of live-terminal availability (D9).
- [Markdown truncation could hide data from an agent] → JSON default, visible truncation notice with totals, configurable caps (D4).
- [Two processes resolving pool settings independently could drift] → One shared settings resolution used by both entrypoints (D1).

- [TLS termination is deployment-side] → The app cannot verify a proxy terminates TLS; non-loopback startup warning plus docs requirement (D7) are the mitigation, and plaintext remains possible if an operator ignores the guidance.
- [Flask intraday routes keep the unhardened cleanup pattern] → Only the MCP intraday path gains mask-proof `close()` in this change; Flask routes retain `close()` in `finally`. Round 5 moves the transient-session bound into shared `get_intraday_data`, so both entrypoints bound fan-out; Flask improvements stop there.
- [Intraday fan-out bound serializes large ticker × event-type calls] → Largest calls take longer; in exchange the terminal session count stays bounded across both entrypoints.
- [Length caps reject previously accepted oversized inputs] → Over-length tickers/fields/expressions/search/override values now fail validation on both MCP and Flask; bounds live in shared validators (D3).
- [Remote-only transport breaks stdio client configs] → Existing subprocess/stdio MCP client configurations stop working; README HTTP client configuration replaces them (breaking, called out in proposal).

## Migration Plan

No data migration; Flask service untouched. Rollout: (1) add dependencies and MCP modules behind the new entrypoint only; (2) validate with a local streamable-http MCP client against the fake-`blpapi` test suite, then against an authorized terminal in a spike session; (3) bind loopback by default, and non-loopback only with a key behind a TLS-terminating proxy or trusted private network per D7. Rollback: stop/remove the MCP entrypoint and its dependencies — Flask routes, pool, and terminal wiring are unchanged, so rollback is process removal, not a code revert of existing behavior. Production data-route enablement still requires the README workflow-approval measurement gate.

### Preserve intraday failure and cancellation outcomes (PR #86)

In both native response callbacks, record a generic rejection message for `responseError` before signaling completion. Keep the raw payload out of client errors. `process_intra` already maps `handler.error` to `ConnectionError`; reuse that path instead of adding a separate tool-layer check, which cannot distinguish rejection from a valid empty series. Ordinary partial success still returns only successful rows.

After `gather(..., return_exceptions=True)` settles, propagate any worker `CancelledError` before filtering ordinary exceptions. Do not treat cancellation as an upstream failure or flatten it as row data. Keep existing worker-owned shutdown confirmation and permit settlement unchanged. This shared behavior also applies to Flask intraday callers; successful response formats remain unchanged.

### Normalize timezone and isolate native shutdown (PR #88)

Trim MCP `tz` before validation and retain that value for timestamp resolution and native dispatch. Validation alone cannot normalize the dispatched value. Leave Flask timezone handling unchanged in this follow-up.

Give MCP native shutdown a dedicated two-worker executor owned by the server lifecycle. The existing two-permit admission limit bounds concurrent stops. A larger shared executor would still allow synchronous calls to consume all workers. Drain the cleanup executor on server shutdown after outstanding intraday work settles. Preserve Flask's executor path and the existing worker-owned stop outcome, permit quarantine, and cancellation behavior. This isolates worker contention; it does not impose a timeout on native `stop()`.

## Open Questions

- Exact extra settings beyond `MCP_MAX_ROWS`/`MCP_MAX_CHARS` (none planned) and the pinned `mcp` upper-bound verification — resolvable during implementation without spec changes.
- FastMCP host-header/DNS-rebinding protection defaults in the pinned version when binding non-loopback — resolve in the transport spike; the spec's auth/key requirements are unaffected either way.
- Whether tier-2 tools should land as one follow-up change or per-service changes (likely per-service: tasvc, instruments, BEQS, calendars) — deferrable until tier-1 is measured on a real terminal.
