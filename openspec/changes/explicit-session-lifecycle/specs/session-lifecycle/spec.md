# Spec Delta

## Purpose

Bounds synchronous Bloomberg sessions per gateway process and prevents abandoned responses from reaching later requests.

## ADDED Requirements

### Requirement: Gateway leases synchronous sessions exclusively
The gateway SHALL create synchronous sessions lazily, lease each to at most one borrower at a time, and reuse healthy sessions. The configured capacity SHALL count idle, leased, and reserved slots, including sessions whose stop could not be confirmed.

#### Scenario: Successful requests reuse sessions
- **WHEN** sequential requests complete their Bloomberg work normally
- **THEN** they can reuse one started session without stopping it after each request

#### Scenario: Concurrent requests stay within capacity
- **WHEN** callers make overlapping synchronous requests
- **THEN** no session has two borrowers and the gateway does not exceed configured capacity

### Requirement: Pool checkout has bounded wait
The gateway SHALL default to two synchronous session slots per process and a one-second wait for a slot. Operators SHALL be able to configure both. Invalid values SHALL fall back to the corresponding default. Exhausted checkout SHALL use the existing route connection-error response without sending a Bloomberg request.

#### Scenario: Pool exhausted
- **WHEN** no slot becomes available within the configured wait
- **THEN** checkout fails without creating a session beyond capacity or sending a request

#### Scenario: Settings absent or invalid
- **WHEN** either setting is missing or invalid
- **THEN** the gateway uses that setting's default without failing startup

### Requirement: Abandoned requests cannot contaminate later calls
After an incomplete receive or a session failure that leaves reuse uncertain, the gateway SHALL invalidate and attempt to stop the session before any later send on that session. It SHALL preserve existing response and error behavior for the call that detects the failure, including field or bulk results collected before a receive timeout.

#### Scenario: Late response after reference timeout
- **WHEN** a field or bulk request times out and its terminal response remains unread
- **THEN** the caller receives the existing timeout result and a later call uses a different session without consuming abandoned events

#### Scenario: Follow-on request within one route
- **WHEN** index member lookup abandons its receive and the route proceeds to another synchronous request
- **THEN** the next request does not use the invalidated session

### Requirement: Intraday work does not retain synchronous leases
Direct tick and bar fetches SHALL NOT acquire a synchronous pool slot. Index tick and bar fetches SHALL release their synchronous lookup lease before starting intraday fan-out, which SHALL retain existing per-fetch session ownership.

#### Scenario: Index tick fetch waits for results
- **WHEN** index membership lookup completes and per-ticker work is still running
- **THEN** the synchronous lookup slot is available to other callers

### Requirement: Session cleanup has an explicit owner
The gateway SHALL reject new checkouts on orderly pool shutdown, stop idle sessions, and dispose of active sessions on return without interrupting their owners. Cleanup SHALL be idempotent and safe after partial construction. Cleanup failures SHALL be logged without replacing the original result or error.

#### Scenario: Shutdown overlaps an active lease
- **WHEN** shutdown starts with one idle session and one active lease
- **THEN** the idle session stops, new checkout fails, and the active session stops when returned

#### Scenario: Stop cannot be confirmed
- **WHEN** stopping a discarded session raises or reports failure
- **THEN** the session never returns to circulation and its slot is not reused for a replacement

#### Scenario: Partial construction
- **WHEN** wrapper construction fails before a session is assigned
- **THEN** cleanup does not raise and the failed construction does not reserve capacity indefinitely
