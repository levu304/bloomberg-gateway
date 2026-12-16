# intraday-request-timeout Specification

## Purpose

Defines bounded completion for async intraday tick/bar fetches: every fetch terminates within a configured deadline, terminal session/service failures fail fast, and failures surface as errors instead of hanging or returning silent empty results.

## Requirements

### Requirement: Intraday fetches terminate within a bounded deadline

An async intraday fetch SHALL terminate within its configured timeout even when no terminal event arrives. The timeout SHALL be configurable by the caller, with a bounded default. On expiry the fetch SHALL raise `TimeoutError`, discard partial results, and stop the session.

The timeout SHALL be finite and strictly positive. Invalid values SHALL raise `ValueError` before a Bloomberg session is created.

#### Scenario: Invalid timeout is rejected before session creation

- **WHEN** the caller passes zero, a negative value, `NaN`, positive infinity, or negative infinity
- **THEN** the fetch raises `ValueError` without creating a Bloomberg session

#### Scenario: Handler never reaches RESPONSE

- **WHEN** a fetch runs with a short configured timeout and the handler never signals completion
- **THEN** the fetch raises `TimeoutError` within the configured bound and the session is stopped

#### Scenario: Normal RESPONSE before deadline

- **WHEN** a tick or bar `RESPONSE` arrives before the deadline
- **THEN** the fetch returns the collected prices exactly as before and the session is stopped

### Requirement: Terminal session and service failures fail fast

A fetch SHALL end promptly, without waiting for the deadline, when the session reports startup failure or termination, or the service reports open failure. The fetch SHALL raise `ConnectionError` and stop the session.

#### Scenario: Session startup failure

- **WHEN** the session status reports `SessionStartupFailure` or `SessionTerminated`
- **THEN** the fetch raises `ConnectionError` promptly instead of spinning until the deadline

#### Scenario: Service open failure

- **WHEN** the service status reports `ServiceOpenFailure` for the requested service
- **THEN** the fetch raises `ConnectionError` promptly instead of spinning until the deadline

### Requirement: Error responses terminate the fetch

A `RESPONSE` carrying `responseError` SHALL terminate the fetch promptly and SHALL NOT leave the fetch waiting for further events, preserving the current return of collected prices for that response.

#### Scenario: responseError in RESPONSE

- **WHEN** a tick or bar `RESPONSE` contains `responseError`
- **THEN** the fetch ends without waiting for the deadline and the session is stopped

### Requirement: Session stops on every exit path

The fetch SHALL stop the session on success, failure, deadline expiry, and caller cancellation. Cancellation SHALL propagate as cancellation rather than being converted into a prices result.

#### Scenario: Caller cancellation

- **WHEN** the caller cancels a fetch still in progress
- **THEN** the session is stopped and no prices are returned to the caller
