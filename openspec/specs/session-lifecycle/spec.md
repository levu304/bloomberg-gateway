# session-lifecycle Specification

## Purpose

Bounds synchronous Bloomberg sessions per gateway process and prevents abandoned responses from reaching later requests.

## Requirements

### Requirement: Gateway leases synchronous sessions exclusively
The gateway SHALL create synchronous sessions lazily, lease each to at most one borrower at a time, and reuse healthy sessions. The configured capacity SHALL count idle, leased, and reserved slots, including sessions whose stop could not be confirmed.

#### Scenario: Successful requests reuse sessions
- **WHEN** sequential requests complete their Bloomberg work normally
- **THEN** they can reuse one started session without stopping it after each request

#### Scenario: Concurrent requests stay within capacity
- **WHEN** callers make overlapping synchronous requests
- **THEN** no session has two borrowers and the gateway does not exceed configured capacity

### Requirement: Pooled route leases end before JSON serialization
Routes SHALL release their synchronous session leases before serializing response bodies to JSON. Response status and body SHALL remain unchanged.

#### Scenario: Serialization does not occupy the only slot
- **GIVEN** a one-slot pool and a route that has completed its Bloomberg work
- **WHEN** JSON serialization blocks
- **THEN** another request can acquire the slot while serialization remains blocked

### Requirement: Pool checkout has bounded wait
The gateway SHALL default to two synchronous session slots per process and a one-second wait for a slot. Operators SHALL be able to configure both. Invalid values SHALL fall back to the corresponding default. Exhausted checkout SHALL use the existing route connection-error response without sending a Bloomberg request.

#### Scenario: Pool exhausted
- **WHEN** no slot becomes available within the configured wait
- **THEN** checkout fails without creating a session beyond capacity or sending a request

#### Scenario: Capacity opens after the checkout deadline
- **GIVEN** a checkout is waiting because the pool has no available slot
- **WHEN** the checkout deadline expires before a session returns to idle or a slot becomes available for creation, and the waiting checkout observes that capacity after reacquiring the pool lock
- **THEN** the waiting checkout SHALL fail through the existing pool-exhausted connection-error path without taking the idle session, reserving a slot, or sending a Bloomberg request

#### Scenario: Settings absent or invalid
- **WHEN** either setting is missing or invalid
- **THEN** the gateway uses that setting's default without failing startup

#### Scenario: Checkout wait exceeds the platform limit
- **WHEN** the configured checkout wait exceeds the platform's maximum supported condition wait
- **THEN** the gateway uses the one-second default and an exhausted checkout follows the existing connection-error path

### Requirement: Abandoned requests cannot contaminate later calls
After an incomplete receive or a session failure that leaves reuse uncertain, the gateway SHALL invalidate and attempt to stop the session before any later send on that session. It SHALL preserve existing response and error behavior for the call that detects the failure, including field or bulk results collected before a receive timeout.

#### Scenario: Late response after reference timeout
- **WHEN** a field or bulk request times out and its terminal response remains unread
- **THEN** the caller receives the existing timeout result and a later call uses a different session without consuming abandoned events

#### Scenario: Field search fails before completion
- **WHEN** field search fails during send, receive, or parsing before it has consumed and processed the final response
- **THEN** the original error propagates and the pool does not return that session to idle
- **AND** replacement requires confirmed stop and does not consume the abandoned response

#### Scenario: Interruption before final response processing completes
- **GIVEN** a pooled synchronous request has begun its native send attempt
- **WHEN** an interruption such as `KeyboardInterrupt` escapes during send, receive, or parsing before final response processing completes
- **THEN** the gateway SHALL invalidate the session and propagate the original interruption unchanged
- **AND** the pool SHALL NOT return the session to idle; it SHALL permit replacement only after confirmed stop and SHALL quarantine the slot if stop is unconfirmed

#### Scenario: Terminal reference event ends the read
- **WHEN** a field or bulk reader sees `REQUEST_FAILURE`, `SESSION_TERMINATED`, or `SESSION_STARTUP_FAILURE` before the final response
- **THEN** the reader invalidates the session and ends iteration without another event poll
- **AND** the caller receives rows already collected in the existing result format

### Requirement: Stalled reference receives release capacity
Field and bulk readers SHALL end iteration on the 21st consecutive non-timeout event that is neither a final response nor a partial response that yields rows. A row-yielding partial response SHALL reset this counter. Timeout events SHALL retain their existing independent limit and SHALL NOT reset the no-progress counter. On either limit, the reader SHALL invalidate the session and preserve collected rows in the existing result format.

#### Scenario: Non-terminal events stall a reference receive
- **GIVEN** a one-slot pool and a field or bulk request that has collected partial rows
- **WHEN** 21 consecutive non-timeout events arrive without a final response or a row-yielding partial response
- **THEN** the reader ends without another poll and returns the collected rows in the existing format
- **AND** after confirmed stop, another caller can check out a fresh session

#### Scenario: Partial rows reset the no-progress counter
- **WHEN** a partial response yields rows after 20 counted events without progress
- **THEN** the reader continues and allows 20 more counted events without progress before the next counted event ends iteration

### Requirement: Empty field search partial responses count as non-progress

Field search SHALL count partial responses that add no rows as non-progress and SHALL reset its non-progress counter only when a partial response adds rows, including field-error rows. Timeout events SHALL retain their independent limit without resetting the non-progress counter. Field search SHALL stop polling and use its existing connection-error path on the 21st counted event.

#### Scenario: Empty partial responses stall field search
- **GIVEN** field search holds a lease in a one-slot pool
- **WHEN** 21 consecutive partial responses add no rows
- **THEN** field search invalidates the session and returns the existing connection error without another poll
- **AND** after confirmed stop, a later checkout can create a fresh session

#### Scenario: Field search rows reset the counter
- **WHEN** a partial response adds a row after 20 counted events
- **THEN** field search continues for 20 more counted events and aborts on the next counted event unless another partial response adds rows or a final response arrives

### Requirement: Terminal session events end synchronous reads immediately
Field search, historical, and BQL readers SHALL invalidate the session and exit through their existing connection-error paths upon observing `SESSION_TERMINATED` or `SESSION_STARTUP_FAILURE` before the final response. They SHALL NOT poll for another event following either message.

#### Scenario: Terminal session message precedes the final response
- **WHEN** field search, historical, or BQL receives either terminal session message before the final response
- **THEN** the request returns through its existing connection-error path without another poll
- **AND** the pool does not return the invalidated session to idle

### Requirement: Follow-on requests do not reuse abandoned sessions
If a composite operation proceeds after an incomplete receive, it SHALL use a fresh session for its next send.

#### Scenario: Follow-on request within one route
- **WHEN** index member lookup abandons its receive and the route proceeds to another synchronous request
- **THEN** the next request does not use the invalidated session

### Requirement: Failed service open prevents pooled reuse
If a synchronous native service open returns false or raises, the gateway SHALL invalidate the pooled session and preserve the current call's existing result or error. It SHALL NOT automatically retry that call. The pool SHALL stop the session on release and SHALL NOT reuse it.

#### Scenario: Failed service open with confirmed stop
- **WHEN** service open fails on a leased session and native stop returns true on release
- **THEN** the current call retains its existing result or error and the slot becomes available for a fresh session

#### Scenario: Failed service open with unconfirmed stop
- **WHEN** service open fails on a leased session and native stop returns false or raises on release
- **THEN** the pool quarantines the slot without creating a replacement for it

### Requirement: Intraday work does not retain synchronous leases
Direct tick and bar fetches SHALL NOT acquire a synchronous pool slot. Index tick and bar fetches SHALL release their synchronous lookup lease before starting intraday fan-out, which SHALL retain existing per-fetch session ownership. After the lookup lease ends, fan-out SHALL NOT call or read the released pooled wrapper; it SHALL use independently captured session configuration or a dedicated transient wrapper.

#### Scenario: Index tick fetch waits for results
- **WHEN** index membership lookup completes and per-ticker work is still running
- **THEN** the synchronous lookup slot is available to other callers

#### Scenario: Released lookup wrapper is not reused by fan-out
- **WHEN** index membership lookup completes and intraday fan-out starts
- **THEN** the pooled wrapper remains available for other checkouts and fan-out does not depend on that wrapper staying idle or healthy

### Requirement: Index validation precedes checkout
The gateway SHALL reject missing `indices` values before attempting session checkout on all index routes that accept that query parameter.

#### Scenario: Missing indices with no pool capacity
- **GIVEN** no pool slot is available
- **WHEN** `/getIndexHistorical`, `/getIndexField`, `/getIndexBulk`, `/getIndexBar`, or `/getIndexTick` receives no `indices` values
- **THEN** the route returns HTTP 200 with the JSON string `Please provide index(es)!`, without attempting checkout or starting fan-out

### Requirement: Forwarded options do not override receive controls
Forwarded reference request options SHALL NOT bind or collide with internal receive controls. The gateway SHALL preserve existing handling of those options.

#### Scenario: Forwarded option matches the abnormal-completion hook name
- **WHEN** `/getIndexField` or `/getIndexBulk` forwards an `on_abnormal` query option with otherwise valid inputs and Bloomberg returns a complete response
- **THEN** the route returns the normal result without a receive argument error or invalidating the session because of that option

### Requirement: Stock report leases cover only Bloomberg work
`/getInfo` SHALL acquire a lease for each synchronous Bloomberg call and release it when that call completes or raises. The report SHALL NOT hold a lease while awaiting FireAnt or processing results outside those calls.

#### Scenario: FireAnt remains pending after bond lookup
- **GIVEN** the pool has one slot and the stock report's Bloomberg bond lookup has completed
- **WHEN** the FireAnt response is still pending
- **THEN** another caller can acquire the slot before the report resumes

### Requirement: Session cleanup has an explicit owner
The gateway SHALL reject new checkouts on orderly pool shutdown, stop idle sessions, and dispose of active sessions on return without interrupting their owners. Cleanup SHALL be idempotent and safe after partial construction. Cleanup failures SHALL be logged without replacing the original result or error. A native stop is confirmed only when it returns true without raising; an exception or false return is an unconfirmed stop.

#### Scenario: Shutdown overlaps an active lease
- **WHEN** shutdown starts with one idle session and one active lease
- **THEN** the idle session stops, new checkout fails, and the active session stops when returned

#### Scenario: Shutdown wins before a reserved session is granted
- **WHEN** shutdown closes the pool after a slot is reserved but before the pool commits the lease grant, including after native creation succeeds
- **THEN** checkout fails with a connection error without issuing a request or returning a lease
- **AND** the pool stops the new session, frees the reservation only after confirmed stop, and quarantines the slot otherwise

#### Scenario: Reserved session becomes an active lease before shutdown
- **WHEN** the pool commits the lease grant before shutdown closes the pool, even if the caller has not yet resumed
- **THEN** checkout succeeds and shutdown does not stop the leased session until it is returned

#### Scenario: Stop cannot be confirmed
- **WHEN** stopping a discarded session raises or returns false
- **THEN** the session never returns to circulation and its slot is not reused for a replacement

#### Scenario: Cleanup confirms stop after a pooled receive abort fails to stop
- **GIVEN** a pooled field search, historical, or BQL receive aborts and attempts to stop its native session
- **WHEN** that stop returns false or raises, but a later stop during lease cleanup succeeds
- **THEN** the original connection error is preserved and the slot stays quarantined until process restart

#### Scenario: Partial construction
- **WHEN** wrapper construction fails before a session is assigned
- **THEN** cleanup does not raise and the failed construction does not reserve capacity indefinitely

#### Scenario: Pooled construction fails after native session creation
- **WHEN** pooled construction fails after a native session was created and its stop cannot be confirmed
- **THEN** the reserved slot is quarantined instead of returning to capacity

### Requirement: Failed session start discards the native session
The gateway SHALL mark a session unusable when its native start raises or reports not started, and SHALL NOT return it to idle or reuse it for a later request.

#### Scenario: Failed start is not reused
- **WHEN** starting a native session raises or reports not started during checkout
- **THEN** checkout reports the existing connection error and a later checkout uses a fresh native session

#### Scenario: Failed start cleanup cannot confirm stop
- **WHEN** cleanup after a failed start cannot confirm the native stop
- **THEN** the slot is quarantined rather than returned to capacity

### Requirement: Unconfirmed stop blocks replacement
When a session must be replaced after invalidation or stop, the gateway SHALL create the replacement only after the old native session's stop is confirmed. An unconfirmed stop during pooled refresh SHALL leave the wrapper unusable and quarantine its slot until process restart, even if later cleanup confirms stop. Standalone wrappers without a pool lease SHALL retain the ability to retry stop on a later start before creating a replacement.

#### Scenario: Refresh stop fails
- **WHEN** an invalidated session's stop raises or returns false during replacement
- **THEN** no replacement session is created and the slot is quarantined on lease release

#### Scenario: Cleanup confirms stop after pooled refresh fails
- **WHEN** an invalidated pooled session's refresh stop raises or returns false, and a later cleanup attempt confirms stop before process restart
- **THEN** the slot remains quarantined and cannot satisfy another checkout

#### Scenario: Confirmed refresh
- **WHEN** the invalidated session's stop is confirmed
- **THEN** a fresh native session starts for the next request
