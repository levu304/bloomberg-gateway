# Spec Delta

## Purpose

Exposes Bloomberg data to MCP clients as typed tools over the gateway's existing pooled, validated terminal access layer, without changing any Flask route behavior.

## ADDED Requirements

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

Tool parameters SHALL be validated before any Bloomberg request is sent, reusing the gateway's existing bounds: required, capped, and blank-free ticker, field, event-type, index, and field-id lists; allowed reference-data override keys; allowed intraday keys; positive integer intraday interval/duration within the existing window rules; and parseable historical start/end dates. Validation errors SHALL name the offending parameter.

#### Scenario: Invalid input rejected without upstream call

- **WHEN** a client calls a tool with an oversized ticker list, unknown override key, or non-positive interval
- **THEN** the call fails with a validation tool error naming the offending parameter and no Bloomberg request is sent

#### Scenario: Blank, oversized-index, and invalid-date input rejected
- **WHEN** a client calls a tool with a blank list element, an oversized index list, or an unparseable historical date
- **THEN** the call fails with a validation tool error naming the offending parameter, no pool lease is acquired, and no Bloomberg request is sent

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

Tool results SHALL default to structured JSON carrying the data rows unchanged. A client MAY request markdown formatting per call; markdown SHALL present the same rows as a table. Format caps SHALL resolve from the same merged runtime configuration (`.env.development` file plus environment) used for transport, host, port, and API-key settings at startup.

#### Scenario: Default JSON returns rows unchanged

- **WHEN** a client calls a data tool without requesting markdown
- **THEN** the result contains the data rows with field names and values unchanged

#### Scenario: Markdown opt-in

- **WHEN** a client requests markdown formatting for a result
- **THEN** the result is a markdown table of the same rows

### Requirement: Visible truncation in formatted output

Formatted output SHALL be capped at a configured row and character limit. When truncation occurs, the result SHALL state that it was truncated and give the untruncated total; truncation SHALL NOT occur silently.

#### Scenario: Large result truncated visibly

- **WHEN** a result exceeds the configured cap
- **THEN** the returned content states it is truncated, states the total row count, and shows only the capped rows

#### Scenario: Small result not marked

- **WHEN** a result is within the cap
- **THEN** the returned content contains all rows and no truncation notice

### Requirement: Structured tool errors

Failures SHALL be returned as tool errors that distinguish validation failures, connection/pool failures, and upstream Bloomberg failures. Error text SHALL NOT be returned as successful data rows. Upstream failure strings returned by any called operation (including index-member lookup for the universe tool) SHALL surface as connection/upstream tool errors, never as data and never as unclassified exceptions.

#### Scenario: Validation error shape

- **WHEN** a tool call fails validation
- **THEN** the tool error identifies the failure as validation and names the offending parameter

#### Scenario: Upstream failure shape

- **WHEN** the Bloomberg service cannot be opened or the session fails
- **THEN** the tool error identifies a connection/upstream failure and contains no data rows

#### Scenario: Universe upstream failure shape
- **WHEN** the universe tool's index-member lookup returns an upstream failure string
- **THEN** the tool error identifies a connection/upstream failure and contains no data rows

### Requirement: Transport defaults to stdio

The server SHALL use stdio transport unless streamable-http transport is explicitly selected. Unselected HTTP transport SHALL NOT open a network listener.

#### Scenario: Default startup is stdio

- **WHEN** the server starts with no transport selection
- **THEN** it serves MCP over stdio and opens no HTTP listener

#### Scenario: Explicit HTTP selection

- **WHEN** streamable-http is explicitly selected
- **THEN** it serves MCP over HTTP on the configured host and port

### Requirement: HTTP bind safety and authentication

The server SHALL require `MCP_API_KEY` to be set before binding HTTP to a non-loopback host, and SHALL refuse startup otherwise. When a key is set, HTTP requests without a valid Bearer token SHALL be rejected. The token comparison SHALL be byte-safe: malformed or non-ASCII `Authorization` values SHALL be rejected as unauthenticated, never as server errors.

#### Scenario: Non-loopback bind without key refused

- **WHEN** HTTP transport is selected with a non-loopback host and no API key is set
- **THEN** startup fails with an error stating an API key is required

#### Scenario: Unauthenticated HTTP request rejected

- **WHEN** an API key is set and a request arrives without a valid Bearer token
- **THEN** the request is rejected and no tool is executed

#### Scenario: Malformed bearer token rejected
- **WHEN** an HTTP request carries a malformed or non-ASCII `Authorization` value while a key is set
- **THEN** the request is rejected as unauthenticated and no tool is executed

#### Scenario: Loopback without key allowed

- **WHEN** HTTP transport is selected on a loopback host with no API key set
- **THEN** the server starts normally

### Requirement: MCP runtime settings documented with safe defaults

All MCP settings (transport, host, port, API key) SHALL be documented in `Bloomberg_API/.env.example` with their defaults. Invalid or missing values SHALL fall back to the documented default without failing startup, except the non-loopback API-key rule above.

#### Scenario: Defaults documented

- **WHEN** a developer inspects `Bloomberg_API/.env.example`
- **THEN** every MCP setting, its recognized values, and its default are documented

#### Scenario: Invalid port falls back

- **WHEN** the configured port is non-numeric or out of range
- **THEN** the documented default port is used and startup proceeds
