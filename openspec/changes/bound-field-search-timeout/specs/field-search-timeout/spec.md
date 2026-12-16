# Spec Delta

## Purpose

Defines bounded completion for Bloomberg field search: every field search terminates instead of waiting forever for a terminal event, and timeout failures surface as `ConnectionError` through the existing route contract.

## ADDED Requirements

### Requirement: Field search terminates when no terminal event arrives

A field search SHALL terminate with `ConnectionError` after a bounded number of `TIMEOUT` events arrive without a terminal `RESPONSE` or `REQUEST_FAILURE`. It SHALL NOT wait indefinitely for a terminal event.

#### Scenario: Only TIMEOUT events arrive

- **WHEN** a field search runs and the session emits only `TIMEOUT` events with no terminal `RESPONSE` or `REQUEST_FAILURE`
- **THEN** the field search raises `ConnectionError` after the bounded timeout count instead of looping forever

#### Scenario: Late RESPONSE after timeout bound is not consumed as success

- **WHEN** `RESPONSE` events are queued after enough `TIMEOUT` events to exceed the bound
- **THEN** the field search raises `ConnectionError` before returning rows from that late `RESPONSE`

### Requirement: Successful field search returns rows unchanged

A field search that receives `PARTIAL_RESPONSE` rows followed by a terminal `RESPONSE` before the timeout bound SHALL return the collected rows exactly as before this change.

#### Scenario: Partial response followed by terminal response

- **WHEN** a field search receives `PARTIAL_RESPONSE` events carrying field rows and then a terminal `RESPONSE`
- **THEN** the field search returns every collected row and does not raise

#### Scenario: Terminal response before timeout bound

- **WHEN** a terminal `RESPONSE` arrives after fewer `TIMEOUT` events than the bound
- **THEN** the field search returns the collected rows normally

### Requirement: Request failure still ends the search without raising

A `REQUEST_FAILURE` SHALL end the field search and return the rows collected so far, preserving current behavior. Only timeout expiry raises `ConnectionError`.

#### Scenario: REQUEST_FAILURE arrives

- **WHEN** a field search receives `REQUEST_FAILURE` on `REQUEST_STATUS`
- **THEN** the field search ends without raising `ConnectionError` and returns the rows collected so far
