# field-search-timeout Specification

## Purpose

Defines bounded completion for Bloomberg field search: every field search terminates instead of waiting forever for a terminal event, timeout failures surface as `ConnectionError` through the existing route contract, and a timed-out search cannot contaminate a later search with events from its abandoned request.

## Requirements

### Requirement: Field search terminates when no terminal event arrives

A field search SHALL terminate with `ConnectionError` after a bounded number of `TIMEOUT` events arrive without a terminal `RESPONSE` or `REQUEST_FAILURE`. The `TIMEOUT` count SHALL be cumulative within one search: `PARTIAL_RESPONSE` events SHALL NOT reset it. It SHALL NOT wait indefinitely for a terminal event.

#### Scenario: Only TIMEOUT events arrive

- **WHEN** a field search runs and the session emits only `TIMEOUT` events with no terminal `RESPONSE` or `REQUEST_FAILURE`
- **THEN** the field search raises `ConnectionError` after the bounded timeout count instead of looping forever

#### Scenario: Late RESPONSE after timeout bound is not consumed as success

- **WHEN** `RESPONSE` events are queued after enough `TIMEOUT` events to exceed the bound
- **THEN** the field search raises `ConnectionError` before returning rows from that late `RESPONSE`

#### Scenario: Cumulative timeouts across partial responses exceed the bound

- **WHEN** a field search receives `PARTIAL_RESPONSE` rows interleaved with `TIMEOUT` events, and the cumulative `TIMEOUT` count exceeds the bound without a terminal event
- **THEN** the field search raises `ConnectionError` instead of returning the partial rows as a completed search

### Requirement: Field search terminates on a non-progress event stream

A field search SHALL terminate with `ConnectionError` after a bounded number of consecutive non-progress events without a terminal event. A non-progress event is an event that is neither a `TIMEOUT`, a `PARTIAL_RESPONSE`, a terminal `RESPONSE`, nor a `REQUEST_FAILURE`. Progress (`PARTIAL_RESPONSE`) SHALL reset the consecutive non-progress count. The field search SHALL NOT loop indefinitely on a stream of non-terminal status events.

#### Scenario: Only session-status events arrive

- **WHEN** a field search runs and the session emits only `SESSION_STATUS` events, with no `TIMEOUT`, response, or failure event
- **THEN** the field search raises `ConnectionError` after the bounded consecutive non-progress count instead of looping forever

#### Scenario: Only non-failure request-status events arrive

- **WHEN** a field search runs and the session emits only `REQUEST_STATUS` events carrying no `REQUEST_FAILURE`
- **THEN** the field search raises `ConnectionError` after the bounded consecutive non-progress count instead of looping forever

### Requirement: Successful field search returns rows unchanged

A field search that receives `PARTIAL_RESPONSE` rows followed by a terminal `RESPONSE` before the timeout bound SHALL return the collected rows exactly as before this change.

#### Scenario: Partial response followed by terminal response

- **WHEN** a field search receives `PARTIAL_RESPONSE` events carrying field rows and then a terminal `RESPONSE`
- **THEN** the field search returns every collected row and does not raise

#### Scenario: Terminal response before timeout bound

- **WHEN** a terminal `RESPONSE` arrives after fewer `TIMEOUT` events than the bound
- **THEN** the field search returns the collected rows normally

#### Scenario: Terminal response exactly at the timeout bound

- **WHEN** a terminal `RESPONSE` arrives after `TIMEOUT` events equal to the bound count, without exceeding it
- **THEN** the field search returns the collected rows normally and does not raise

### Requirement: Request failure still ends the search without raising

A `REQUEST_FAILURE` SHALL end the field search and return the rows collected so far, preserving current behavior. Only timeout expiry raises `ConnectionError`.

#### Scenario: REQUEST_FAILURE arrives

- **WHEN** a field search receives `REQUEST_FAILURE` on `REQUEST_STATUS`
- **THEN** the field search ends without raising `ConnectionError` and returns the rows collected so far

### Requirement: Timed-out search cannot contaminate a later search

When a field search raises `ConnectionError` on timeout expiry (by `TIMEOUT` count or non-progress count), it SHALL stop the session before raising. Events belonging to the abandoned request SHALL NOT be consumed by a later search. A later search on the same instance SHALL NOT return rows from the abandoned request and SHALL NOT terminate on the abandoned request's terminal event.

#### Scenario: Late terminal event queued after timeout raise

- **WHEN** a field search raises `ConnectionError` on timeout expiry and a late `RESPONSE` for the abandoned request arrives afterwards
- **THEN** the session has been stopped, and a later search on the same instance returns no rows carried by that late `RESPONSE`

#### Scenario: Session stop failure does not mask the timeout error

- **WHEN** a field search reaches timeout expiry and stopping the session itself raises an exception
- **THEN** the field search still raises the timed-out `ConnectionError`, not the stop exception, and logs the stop failure
