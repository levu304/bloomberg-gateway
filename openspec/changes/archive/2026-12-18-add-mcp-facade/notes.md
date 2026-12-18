# Implementation notes (spikes)

## 1.1 FieldInfoRequest shape (verified 2026-12-17)

- Installed package: `blpapi==3.26.11.1`. Schemas are server-side/dynamic
  (not in the Python stubs); the string `FieldInfoRequest` is present in the
  installed native library.
- Bloomberg `blpapi-http` guide (FieldInfo; request schema A.3.3): request
  specifies at least one field by id or mnemonic, plus
  `"returnFieldDocumentation": "true"` for documentation text.
  Example payload: `{ "id": ["NAME"], "returnFieldDocumentation": "true" }`.
- Classic `SimpleFieldInfoExample.py` (blpapi examples): on service
  `"//blp/apiflds"`, `createRequest("FieldInfoRequest")`, then
  `request.append("id", <mnemonic-or-id>)` per field and
  `request.set("returnFieldDocumentation", True)`.
- Response: each message has `fieldData`; each entry has `id` and either
  `fieldInfo` (`mnemonic`, `description`, `datatype`, `documentation`,
  `categoryName`, `property`, `overrides`, `ftype`) or `fieldError`
  (`message`). Mirrors the existing `field_search` reader shape.
- Reader plan: `BloombergApi.field_info(field_ids)` uses
  `_consume_bounded_events` (same bounded/invalidate discipline as
  historical/BQL readers), returns rows preserving per-field errors as
  `{"fieldId": ..., "errorMsg": ...}` like `field_search`.

## 1.2 mcp SDK surface (verified 2026-12-17, mcp==1.30.0)

Deps were added first (task 1.3) because the spike needs the package.

- `FastMCP(name, host=..., port=..., transport_security=...)`;
  `@mcp.tool()` registers tools; `await mcp.list_tools()` /
  `mcp.call_tool(name, args)` exist in-process.
- `mcp.run(transport="stdio"|"sse"|"streamable-http")` (sync).
  `mcp.streamable_http_app()` returns a Starlette ASGI app (path `/mcp`
  by default) usable under `uvicorn` — used for the Bearer middleware.
- `mcp.server.fastmcp.exceptions.ToolError` for tool errors.
- Host-header/DNS-rebinding defaults (installed source,
  `mcp/server/fastmcp/server.py:191`): when `transport_security is None`
  and host is `127.0.0.1`/`localhost`/`::1`, protection is auto-enabled
  with `allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*"]`.
  For non-loopback hosts protection stays off unless
  `transport_security=TransportSecuritySettings(...)` is passed — our
  Bearer gate is the non-loopback control (spec D7); no extra
  transport_security config planned, since a wrong allowlist would
  reject legitimate clients and the key gate covers the requirement.
- Spike result: throwaway FastMCP server under uvicorn on
  `127.0.0.1:8765/mcp` answered `tools/list` (`['ping']`) and a tool
  call (`{"echo": "hi"}`, `isError=False`) via `streamablehttp_client`.

## 1.3 Dependencies

- `uv add --package bloomberg-api "mcp>=1.18,<2" pydantic uvicorn`
  resolved `mcp==1.30.0`, `pydantic==2.14.4`, `uvicorn==0.58.0`.
- `uv run python -c "import mcp, pydantic, uvicorn"` succeeds (Python 3.11).

## 6.2 Authorized-terminal spike

- Skipped in this change: no authorized-terminal spike was run, so no
  real-terminal latency or session-count results are recorded and no
  production claims are made. Results above are fake-`blpapi` only.
  Execution stops at the existing workflow-approval caveat in README
  (reference-data requests returned `LIMIT / WORKFLOW_REVIEW_NEEDED`
  until workflow approval): re-measure each tier-1 tool through a real
  MCP client with Flask also running on an authorized terminal before
  production enablement.
