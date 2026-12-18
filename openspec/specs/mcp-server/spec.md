# mcp-server Specification

## Purpose

Exposes Bloomberg data to MCP clients as typed tools over the gateway's existing pooled, validated terminal access layer, without changing Flask route code; shared-helper failure-surfacing changes Flask outcomes only through existing Flask error mapping (see design D8).

## Requirements

### Requirement: Tier-1 MCP tool surface

The MCP server SHALL advertise exactly nine tools: `bloomberg_get_reference_data`, `bloomberg_get_historical_data`, `bloomberg_get_bulk_data`, `bloomberg_get_intraday_bars`, `bloomberg_get_intraday_ticks`, `bloomberg_run_bql`, `bloomberg_search_fields`, `bloomberg_get_field_info`, and `bloomberg_get_universe`. Each advertised tool SHALL carry a non-empty description stating its purpose and key parameter formats, so MCP clients can use the tools without out-of-band documentation.

#### Scenario: Tool list contains only tier-1 tools

- **WHEN** an MCP client lists tools on the server
- **THEN** the nine tier-1 tools are present and no tier-2 tool (technical analysis, security search, screening, calendars, estimates, ownership, supply chain) is advertised

#### Scenario: Tool descriptions advertised
- **WHEN** an MCP client lists tools on the server
- **THEN** every advertised tool has a non-empty description

#### Scenario: Tool call reaches the matching data operation

- **WHEN** a client calls `bloomberg_get_reference_data` with securities and fields
- **THEN** the result is the reference data for those securities and fields, equivalent to the `/getField` operation

### Requirement: Validation before any terminal request

Tool parameters SHALL be validated before any Bloomberg request is sent, reusing the gateway's existing bounds: required, capped, blank-free, and length-capped ticker, field, event-type, index, and field-id lists; length-capped free-text parameters (BQL expression, search, override values); allowed override and intraday keys; positive integer interval/duration within the window rules; and parseable historical dates. Validation errors SHALL name the offending parameter.

#### Scenario: Unsupported override value rejected before leasing
- **WHEN** a reference or bulk tool receives an allowed override key with an object, array, null, or non-finite number as its value
- **THEN** the tool returns a validation error naming the override key before acquiring a pool lease
- **AND** strings within the existing length limit, booleans, integers, and finite floats remain valid override value types

#### Scenario: Invalid input rejected without upstream call

- **WHEN** a client calls a tool with an oversized ticker list, unknown override key, or non-positive interval
- **THEN** the call fails with a validation tool error naming the offending parameter and no Bloomberg request is sent

#### Scenario: Blank, oversized-index, and invalid-date input rejected
- **WHEN** a client calls a tool with a blank list element, an oversized index list, or an unparseable historical date
- **THEN** the call fails with a validation tool error naming the offending parameter, no pool lease is acquired, and no Bloomberg request is sent

#### Scenario: Empty event-type list rejected

- **WHEN** an intraday tool is called with an empty `eventTypes` list
- **THEN** the call fails with a validation tool error naming `eventTypes` and no transient session is constructed

#### Scenario: Field-id errors name field_ids
- **WHEN** `bloomberg_get_field_info` is called with an oversized or blank-containing `field_ids` list
- **THEN** the call fails with a validation tool error naming `field_ids` and no pool lease is acquired

#### Scenario: Oversized string rejected
- **WHEN** a client calls a tool with an over-length list element, an over-length BQL `expression` or field-search `search`, or an over-length override value
- **THEN** the call fails with a validation tool error naming the offending parameter, no pool lease is acquired, and no Bloomberg request is sent

#### Scenario: Invalid intraday time parameter rejected before session construction
- **WHEN** an intraday tool receives an unrecognized or blank `tz`, or a supplied `start_datetime` or `end_datetime` that does not parse as `YYYY-MM-DDTHH:MM:SS`
- **THEN** it returns a validation tool error naming the invalid parameter without constructing a transient session or sending a Bloomberg request, even if only one datetime was supplied

MCP intraday tools SHALL use the same normalized timezone name for validation, timestamp resolution, and native dispatch.

#### Scenario: Whitespace around a valid timezone name
- **WHEN** an MCP bar or tick call supplies a valid `tz` surrounded by whitespace
- **THEN** it uses the trimmed name and behaves as if the client supplied that name without whitespace, including for windows with no explicit endpoints

#### Scenario: Explicit MCP tick timestamps use the requested timezone
- **WHEN** the tick tool receives one or both explicit timestamps
- **THEN** the native request uses the instants represented by those wall-clock times in `tz`, defaulting to `Asia/Ho_Chi_Minh`, independent of the server timezone
- **AND** a missing endpoint is derived from the supplied endpoint using the effective duration

#### Scenario: Ambiguous or nonexistent tick timestamp rejected
- **WHEN** an explicit tick timestamp is ambiguous or nonexistent in the selected timezone
- **THEN** the tool returns a validation error naming that timestamp parameter before constructing a native session

#### Scenario: Unsupported tick adjustment rejected
- **WHEN** the tick tool receives a non-null `adjust` value
- **THEN** the tool returns a validation error naming `adjust` before constructing a native session

#### Scenario: Reversed intraday window rejected before session construction
- **WHEN** an MCP intraday tool or Flask intraday route receives two valid explicit timestamps and `end_datetime` precedes `start_datetime`
- **THEN** it rejects the request as a validation error naming `end_datetime` before acquiring intraday capacity, constructing a transient session, or sending a Bloomberg request

#### Scenario: Valid input proceeds

- **WHEN** a client calls a tool with parameters within all bounds
- **THEN** the matching data operation is invoked with those parameters

### Requirement: Pooled session leases for synchronous tools

Synchronous tools SHALL obtain a Bloomberg session through the session pool and SHALL release the lease before formatting or serializing the result. The MCP process SHALL use its own pool instance with the existing per-process defaults.

#### Scenario: Lease released before serialization

- **GIVEN** a one-slot MCP pool and a completed reference-data request
- **WHEN** result formatting blocks
- **THEN** another tool call can acquire the slot while formatting remains blocked

#### Scenario: Pool exhausted fails without sending

- **WHEN** no pool slot becomes available within the configured wait
- **THEN** the tool call fails with a connection tool error and no Bloomberg request is sent

### Requirement: Structured JSON output by default

Tool results SHALL default to structured JSON carrying the data rows unchanged. A client MAY request markdown formatting per call; markdown SHALL present the same rows as a table, with columns derived only from displayed rows. Format caps SHALL resolve from the same merged runtime configuration (`.env.development` plus environment) used for host, port, and API-key settings. Markdown header names SHALL escape pipes and newlines like cell values.

#### Scenario: Default JSON returns rows unchanged

- **WHEN** a client calls a data tool without requesting markdown
- **THEN** the result contains the data rows with field names and values unchanged

#### Scenario: Markdown opt-in

- **WHEN** a client requests markdown formatting for a result
- **THEN** the result is a markdown table of the same rows

#### Scenario: Columns from displayed rows only

- **WHEN** a markdown result is truncated and omitted rows carry keys absent from the displayed rows
- **THEN** the table header contains only columns of the displayed rows

### Requirement: Visible truncation in formatted output

Formatted output SHALL be capped at a configured row and character limit, and final output including header and notice SHALL NOT exceed the limit. When truncation occurs, output SHALL state it was truncated with the untruncated total and a shown-row count equal to the rows actually present; truncation SHALL NOT be silent. The complete notice SHALL never be cut: rows are omitted before the header. A character cap below the documented safe floor SHALL fall back to the default.

#### Scenario: Large result truncated visibly

- **WHEN** a result exceeds the configured cap
- **THEN** the returned content states it is truncated, states the total row count, and shows only the capped rows

#### Scenario: Small result not marked

- **WHEN** a result is within the cap
- **THEN** the returned content contains all rows and no truncation notice

#### Scenario: Character-cap truncation count accurate

- **WHEN** a result exceeds the character cap before the row cap
- **THEN** the truncation notice states the total row count and a shown count equal to the data rows present in the returned content

#### Scenario: Character cap is a hard bound
- **WHEN** markdown output is truncated by the character cap
- **THEN** the returned content length does not exceed the configured character limit, counting header and truncation notice

#### Scenario: Tiny cap keeps complete notice
- **WHEN** a result is truncated and the configured character cap cannot fit any data row alongside header and notice
- **THEN** the returned content contains the complete truncation notice with the total row count and a shown count equal to the data rows present, and its length does not exceed the configured cap

#### Scenario: Sub-floor character cap falls back
- **WHEN** `MCP_MAX_CHARS` is configured below the documented safe floor
- **THEN** the default character cap applies

### Requirement: Structured tool errors

Failures SHALL be returned as tool errors distinguishing validation, connection/pool, and upstream failures; error text SHALL NOT be returned as data. Upstream failure strings, field-search service-open failures, and malformed or empty index-member results SHALL surface as connection/upstream tool errors, never as data or unclassified exceptions. Unexpected handler or operation exceptions SHALL surface as generic classified tool errors, details logged server-side only.

#### Scenario: Validation error shape

- **WHEN** a tool call fails validation
- **THEN** the tool error identifies the failure as validation and names the offending parameter

#### Scenario: Upstream failure shape

- **WHEN** the Bloomberg service cannot be opened or the session fails
- **THEN** the tool error identifies a connection/upstream failure and contains no data rows

#### Scenario: Universe upstream failure shape
- **WHEN** the universe tool's index-member lookup returns an upstream failure string
- **THEN** the tool error identifies a connection/upstream failure and contains no data rows

#### Scenario: Malformed index-member rows surface as upstream failure
- **WHEN** the index-member lookup returns a row missing the member value, a null member value, or no members for a requested index
- **THEN** the tool error identifies a connection/upstream failure and contains no data rows

#### Scenario: Field search service-open failure
- **WHEN** `bloomberg_search_fields` cannot open the `//blp/apiflds` service
- **THEN** the tool error identifies a connection/upstream failure and contains no data rows, instead of an empty successful result

#### Scenario: Field-info service-open failure
- **WHEN** `bloomberg_get_field_info` cannot open `//blp/apiflds`
- **THEN** the underlying field-info operation raises `ConnectionError` and the tool returns a connection error with no data rows

#### Scenario: Unexpected exception classified
- **WHEN** a handler or called operation raises an exception other than a validation or connection error
- **THEN** the tool returns a connection/upstream tool error with a generic message and no data rows, and the traceback is logged server-side

### Requirement: Bounded, cleanup-safe intraday execution

Intraday tools SHALL use transient `ApiBB` instances. Each MCP server SHALL cap live native intraday sessions at two across bar and tick calls, including fan-out. Unconfirmed shutdown SHALL consume capacity until restart. Excess requests SHALL wait if capacity can return, or fail with a connection error otherwise. Cleanup SHALL run on success, error, and cancellation without masking the original outcome. If every request fails, the tool SHALL return a connection error.

#### Scenario: Intraday concurrency bounded

- **WHEN** more intraday tool calls run concurrently than the bound
- **THEN** no more than two transient sessions exist at once and excess calls wait

#### Scenario: Intra-call fan-out bounded

- **WHEN** one intraday call requests multiple tickers and multiple event types
- **THEN** no more than two transient native sessions exist at once and excess per-request work waits

#### Scenario: Overlapping bar and tick fan-out shares capacity

- **WHEN** bar and tick calls overlap and their combined fan-out needs more than two native sessions
- **THEN** peak live native sessions across both calls is at most two, and queued requests start only when cleanup frees capacity

#### Scenario: Cleanup failure does not mask success

- **WHEN** an intraday call succeeds but transient cleanup raises
- **THEN** the client receives the successful data

#### Scenario: Cleanup failure does not mask error

- **WHEN** an intraday call fails and transient cleanup also raises
- **THEN** the client receives the original classified tool error

After constructing a native intraday session, the server SHALL attempt shutdown even if startup fails. Shutdown SHALL NOT replace the original startup error or block unrelated MCP requests. The acquired permit SHALL remain held until shutdown outcome is known.

#### Scenario: Native startup fails after construction
- **WHEN** a constructed native session fails to start by returning false or raising
- **THEN** the server attempts shutdown and preserves the startup failure for existing tool error handling
- **AND** confirmed shutdown restores the permit, while unconfirmed shutdown quarantines it until process restart

#### Scenario: Slow shutdown does not stall unrelated requests
- **WHEN** native shutdown is pending and another MCP request does not depend on the held intraday permit
- **THEN** that request can complete before shutdown returns
- **AND** cancelling the intraday call during shutdown does not release its permit early or discard the shutdown outcome

MCP native intraday shutdown SHALL NOT wait for synchronous tool worker capacity.

#### Scenario: Synchronous tool workers are saturated
- **WHEN** all synchronous tool workers are busy and an intraday request times out or is cancelled after constructing a native session
- **THEN** shutdown starts without waiting for any synchronous worker to finish
- **AND** the permit remains held until shutdown completes, then is restored on confirmed shutdown or quarantined otherwise

#### Scenario: Native shutdown cannot be confirmed

- **WHEN** native shutdown raises or otherwise cannot be confirmed
- **THEN** the server logs the cleanup failure, does not reuse that permit, and admits work only against remaining capacity
- **AND** if both permits are quarantined, queued and subsequent native work fail with a connection error without creating a session

#### Scenario: Cancellation preserves cleanup-dependent capacity

- **WHEN** a running native intraday request is cancelled on Python 3.10 or 3.11
- **THEN** cancellation propagates and the permit remains held until cleanup finishes
- **AND** confirmed shutdown restores the permit, while unconfirmed shutdown quarantines it until process restart

### Requirement: Intraday fan-out outcome handling

Native intraday bar and tick `responseError` responses SHALL count as upstream failures, not valid empty data. When no worker is cancelled, ordinary failures SHALL NOT discard results from successful workers. If any worker is cancelled, the shared intraday call SHALL propagate cancellation after cleanup and permit settlement, without returning data.

#### Scenario: All intraday requests fail

- **WHEN** every per-ticker intraday request in a call fails
- **THEN** the tool error identifies a connection failure and contains no data rows

#### Scenario: Bloomberg rejects all bar or tick requests
- **WHEN** every native request returns `responseError`
- **THEN** the MCP call returns a connection tool error with no data rows or raw upstream error payload

#### Scenario: Valid empty data or ordinary partial success
- **WHEN** at least one native request succeeds and no worker is cancelled
- **THEN** the tool returns only rows from successful requests, or a successful empty result if they have no rows

#### Scenario: A single worker is cancelled
- **WHEN** one worker is cancelled while its siblings may still return data
- **THEN** the shared call propagates cancellation after worker cleanup and permit settlement, without returning sibling results

#### Scenario: Partial intraday failure

- **WHEN** some per-ticker intraday requests fail and others succeed
- **THEN** rows from the successful requests are returned and each failure is logged

### Requirement: Remote-only streamable-http transport

The server SHALL serve MCP exclusively over streamable-http on the configured host and port at every startup. It SHALL NOT serve stdio or SSE transport, and no transport-selection setting SHALL change this.

#### Scenario: Default startup serves HTTP

- **WHEN** the server starts with no host or port configuration
- **THEN** it serves MCP over streamable-http on the default loopback host and port, with an HTTP listener open

#### Scenario: Configured bind used

- **WHEN** `MCP_HOST` and `MCP_PORT` are configured
- **THEN** the server serves streamable-http on that host and port

### Requirement: HTTP bind safety and authentication

The server SHALL require `MCP_API_KEY` before serving on a non-loopback host and refuse startup otherwise. With a key set, requests without a valid Bearer token, or with more than one `Authorization` header, SHALL be rejected unauthenticated with `WWW-Authenticate: Bearer`; token comparison SHALL be byte-safe. Non-loopback startup SHALL warn plaintext. Loopback classification SHALL normalize case and bracketed IPv6, and loopback binds SHALL enable DNS-rebinding protection.

#### Scenario: Non-loopback bind without key refused

- **WHEN** the server starts with a non-loopback host and no API key is set
- **THEN** startup fails with an error stating an API key is required

#### Scenario: Unauthenticated HTTP request rejected

- **WHEN** an API key is set and a request arrives without a valid Bearer token
- **THEN** the request is rejected and no tool is executed

#### Scenario: Malformed bearer token rejected
- **WHEN** an HTTP request carries a malformed or non-ASCII `Authorization` value while a key is set
- **THEN** the request is rejected as unauthenticated and no tool is executed

#### Scenario: Duplicate Authorization rejected
- **WHEN** an API key is set and a request carries two `Authorization` headers, one of them valid
- **THEN** the request is rejected as unauthenticated and no tool is executed

#### Scenario: Loopback host variants protected
- **WHEN** `MCP_HOST` is a loopback variant such as `LOCALHOST` or `[::1]`
- **THEN** it is treated as loopback for the API-key startup rule and receives DNS-rebinding protection matching the bind host

#### Scenario: Bracketed IPv6 starts with loopback protection
- **GIVEN** IPv6 loopback is available
- **WHEN** the server starts with `MCP_HOST=[::1]` and no API key
- **THEN** it listens on `::1`, accepts an MCP handshake with matching bracketed IPv6 Host and Origin values, and rejects foreign Host or Origin values before tool execution

#### Scenario: Loopback without key allowed

- **WHEN** the server starts on a loopback host with no API key set
- **THEN** the server starts normally

#### Scenario: Non-default loopback bind has rebinding protection
- **WHEN** the server starts keyless on a non-default loopback host such as `127.0.0.2`
- **THEN** requests with a foreign `Host` are rejected without tool execution, and requests with a matching loopback `Host` proceed

#### Scenario: Unauthenticated response carries Bearer challenge

- **WHEN** a request is rejected for a missing or invalid Bearer token
- **THEN** the 401 response includes a `WWW-Authenticate: Bearer` header

#### Scenario: Non-loopback startup warns plaintext

- **WHEN** the server starts on a non-loopback host with an API key set
- **THEN** the startup log warns that credentials and data traverse plaintext HTTP unless a TLS-terminating proxy fronts the server

### Requirement: MCP runtime settings documented with safe defaults

All MCP settings (host, port, API key, format caps) SHALL be documented in `Bloomberg_API/.env.example` with their defaults. There SHALL be no transport-selection setting. Invalid or missing values SHALL fall back to the documented default without failing startup, except the non-loopback API-key rule above. Documentation SHALL recommend a long random `MCP_API_KEY` (at least 32 characters) and proxy rate-limiting of rejected authentication attempts.

#### Scenario: Defaults documented

- **WHEN** a developer inspects `Bloomberg_API/.env.example`
- **THEN** every MCP setting, its recognized values, and its default are documented, and no transport-selection setting is present

#### Scenario: Invalid port falls back

- **WHEN** the configured port is non-numeric or out of range
- **THEN** the documented default port is used and startup proceeds
