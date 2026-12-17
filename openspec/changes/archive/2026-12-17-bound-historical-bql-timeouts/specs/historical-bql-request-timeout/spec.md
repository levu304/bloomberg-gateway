# historical-bql-request-timeout Specification

## Purpose

Defines bounded completion for Bloomberg historical-data and BQL requests: every such request terminates instead of waiting forever for a terminal event, timeout and request-failure conditions surface as `ConnectionError` through the existing route contract, and an abandoned request cannot contaminate a later call with its events.

## ADDED Requirements

### Requirement: Historical and BQL requests terminate on a TIMEOUT stream

A historical-data or BQL request SHALL terminate with `ConnectionError` after a bounded number of `TIMEOUT` events arrive without a terminal `RESPONSE` or `REQUEST_FAILURE`. The `TIMEOUT` count SHALL be cumulative within one request: `PARTIAL_RESPONSE` events SHALL NOT reset it. A request SHALL NOT wait indefinitely for a terminal event.

#### Scenario: Only TIMEOUT events arrive

- **WHEN** a historical-data or BQL request runs and the session emits only `TIMEOUT` events with no terminal `RESPONSE` or `REQUEST_FAILURE`
- **THEN** the request raises `ConnectionError` after the bounded timeout count instead of looping forever

#### Scenario: Cumulative timeouts across partial responses exceed the bound

- **WHEN** a request receives `PARTIAL_RESPONSE` results interleaved with `TIMEOUT` events, and the cumulative `TIMEOUT` count exceeds the bound without a terminal event
- **THEN** the request raises `ConnectionError` instead of returning the partial results as a completed request

#### Scenario: Late RESPONSE after timeout bound is not consumed as success

- **WHEN** `RESPONSE` events are queued after enough `TIMEOUT` events to exceed the bound
- **THEN** the request raises `ConnectionError` before returning results from that late `RESPONSE`

### Requirement: Historical and BQL requests terminate on a non-progress event stream

A historical-data or BQL request SHALL terminate with `ConnectionError` after a bounded number of consecutive non-progress events without a terminal event. A non-progress event is an event that is neither a `TIMEOUT`, a `PARTIAL_RESPONSE`, a terminal `RESPONSE`, nor a `REQUEST_FAILURE`. Progress — a `PARTIAL_RESPONSE` yielding at least one parsed result — SHALL reset the consecutive non-progress count. A `PARTIAL_RESPONSE` yielding no parsed results SHALL count as a non-progress event.

#### Scenario: Only session-status events arrive

- **WHEN** a request runs and the session emits only `SESSION_STATUS` events, with no `TIMEOUT`, response, or failure event
- **THEN** the request raises `ConnectionError` after the bounded consecutive non-progress count instead of looping forever

#### Scenario: Only non-failure request-status events arrive

- **WHEN** a request runs and the session emits only `REQUEST_STATUS` events carrying no `REQUEST_FAILURE`
- **THEN** the request raises `ConnectionError` after the bounded consecutive non-progress count instead of looping forever

#### Scenario: Partial response resets the non-progress count

- **WHEN** non-progress events below the bound are followed by a `PARTIAL_RESPONSE` carrying results, then further non-progress events below the bound, then a terminal `RESPONSE`
- **THEN** the request returns the collected results normally and does not raise

#### Scenario: Content-free partial responses do not reset the non-progress count

- **WHEN** a request receives only `PARTIAL_RESPONSE` events carrying no parsed results, with no terminal `RESPONSE` or `REQUEST_FAILURE`
- **THEN** the request raises `ConnectionError` after the bounded consecutive non-progress count instead of looping forever

### Requirement: Request failure terminates historical and BQL requests with an error

A `REQUEST_FAILURE` received on `REQUEST_STATUS` SHALL terminate a historical-data or BQL request immediately with `ConnectionError`, without waiting for a terminal `RESPONSE` and without returning results collected from earlier partial responses.

#### Scenario: REQUEST_FAILURE arrives before any response

- **WHEN** a request receives `REQUEST_FAILURE` on `REQUEST_STATUS` as its first event
- **THEN** the request raises `ConnectionError` promptly instead of continuing to wait

#### Scenario: REQUEST_FAILURE arrives after partial responses

- **WHEN** a request receives `PARTIAL_RESPONSE` results and then `REQUEST_FAILURE` on `REQUEST_STATUS`
- **THEN** the request raises `ConnectionError` and does not return the partial results

### Requirement: Successful historical and BQL requests return results unchanged

A historical-data or BQL request that receives `PARTIAL_RESPONSE` results followed by a terminal `RESPONSE` before the timeout bound is exceeded SHALL return the collected results exactly as before this change.

#### Scenario: Partial response followed by terminal response

- **WHEN** a request receives `PARTIAL_RESPONSE` events carrying results and then a terminal `RESPONSE`
- **THEN** the request returns every collected result and does not raise

#### Scenario: Terminal response before timeout bound

- **WHEN** a terminal `RESPONSE` arrives after fewer `TIMEOUT` events than the bound
- **THEN** the request returns the collected results normally

#### Scenario: Terminal response exactly at the timeout bound

- **WHEN** a terminal `RESPONSE` arrives after `TIMEOUT` events equal to the bound count, without exceeding it
- **THEN** the request returns the collected results normally and does not raise

### Requirement: Abandoned request cannot contaminate a later call

When a historical-data or BQL request raises `ConnectionError` (timeout count, non-progress count, or `REQUEST_FAILURE`), it SHALL stop the session before raising and SHALL log the distinct termination cause, including the failure message for `REQUEST_FAILURE`. A later call on the same instance SHALL NOT consume the abandoned request's events, return its results, or terminate on its terminal event.

#### Scenario: Late terminal event queued after timeout raise

- **WHEN** a request raises `ConnectionError` on timeout expiry and a late `RESPONSE` for the abandoned request arrives afterwards
- **THEN** the session has been stopped, and a later call on the same instance returns no results carried by that late `RESPONSE`

#### Scenario: Session stop failure does not mask the error

- **WHEN** a request is terminating with `ConnectionError` and stopping the session itself raises an exception
- **THEN** the request still raises the original `ConnectionError`, not the stop exception, and logs the stop failure

#### Scenario: Termination cause is recorded distinctly

- **WHEN** a request terminates by timeout bound, by non-progress bound, or by `REQUEST_FAILURE`
- **THEN** the log records the distinct cause for that termination, and for `REQUEST_FAILURE` includes the failure message, while the route-facing `ConnectionError` message remains the existing generic one
