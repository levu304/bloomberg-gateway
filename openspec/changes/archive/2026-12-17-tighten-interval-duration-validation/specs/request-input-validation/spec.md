# Spec Delta

## MODIFIED Requirements

### Requirement: Intraday windows are bounded

On `/getBar` and `/getTick`, a supplied `duration` SHALL be an integer in `1..2592000` and a supplied `interval` SHALL be an integer in `1..1440`. When both `start_datetime` and `end_datetime` are supplied and parseable, the end SHALL NOT be more than 30 days after the start. Violations SHALL return HTTP 400 before any Bloomberg call.

#### Scenario: Duration over the cap rejected

- **WHEN** a request to `/getTick` carries `duration=2592001`
- **THEN** the response is HTTP 400 and the upstream data method is not invoked

#### Scenario: Malformed interval rejected

- **WHEN** a request to `/getBar` carries `interval=abc`
- **THEN** the response is HTTP 400 and the upstream data method is not invoked

#### Scenario: Date range over 30 days rejected

- **WHEN** a request to `/getBar` carries `start_datetime=2024-01-01T00:00:00` and `end_datetime=2024-03-01T00:00:00`
- **THEN** the response is HTTP 400 and the upstream data method is not invoked

#### Scenario: Date range within 30 days accepted

- **WHEN** a request to `/getTick` carries `start_datetime=2024-01-01T00:00:00` and `end_datetime=2024-01-31T00:00:00`
- **THEN** the request proceeds and the upstream data method is invoked

#### Scenario: Interval below the range rejected

- **WHEN** a request to `/getBar` carries `interval=0`
- **THEN** the response is HTTP 400, the response body names `interval`, and the upstream data method is not invoked

#### Scenario: Interval above the range rejected

- **WHEN** a request to `/getTick` carries `interval=1441`
- **THEN** the response is HTTP 400, the response body names `interval`, and the upstream data method is not invoked

#### Scenario: Interval at the range bounds accepted

- **WHEN** a request to `/getBar` carries `interval=1` and another carries `interval=1440`
- **THEN** both requests proceed and the upstream data method receives the integer values

#### Scenario: Duration at or below zero rejected

- **WHEN** a request to `/getTick` carries `duration=0`
- **THEN** the response is HTTP 400, the response body names `duration`, and the upstream data method is not invoked

#### Scenario: Negative duration rejected

- **WHEN** a request to `/getBar` carries `duration=-3600`
- **THEN** the response is HTTP 400, the response body names `duration`, and the upstream data method is not invoked

#### Scenario: Malformed duration rejected

- **WHEN** a request to `/getTick` carries `duration=abc`
- **THEN** the response is HTTP 400, the response body names `duration`, and the upstream data method is not invoked

#### Scenario: Empty interval rejected

- **WHEN** a request to `/getBar` carries `interval=`
- **THEN** the response is HTTP 400, the response body names `interval`, and the upstream data method is not invoked

#### Scenario: Valid interval and duration forwarded as integers

- **WHEN** a request to `/getBar` carries `tickers`, `eventTypes`, `interval=5`, and `duration=3600`
- **THEN** the request proceeds and the upstream data method receives `interval` and `duration` as integers, not strings
