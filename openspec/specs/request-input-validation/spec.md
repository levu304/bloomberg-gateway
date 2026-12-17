# request-input-validation Specification

## Purpose

Bounds and allowlists HTTP query inputs on the gateway's ticker-level routes so a single request cannot trigger unbounded Bloomberg fetches, arbitrary override fieldIds, or silent full-index expansion.

## Requirements

### Requirement: Ticker lists are bounded and required

Every request to `/getField`, `/getBulk`, `/getBar`, or `/getTick` SHALL carry between 1 and 100 `tickers` values. Zero tickers and more than 100 tickers SHALL be rejected with HTTP 400 before any Bloomberg call.

#### Scenario: Tickers within the cap

- **WHEN** a request to `/getField` carries 1 to 100 `tickers` values
- **THEN** the request proceeds and the upstream data method is invoked with those tickers

#### Scenario: Empty tickers rejected with no index expansion

- **WHEN** a request to `/getField` carries no `tickers` values
- **THEN** the response is HTTP 400, the upstream data method is not invoked, and no VNINDEX, VHINDEX, or VHUINDEX member fetch occurs

#### Scenario: Oversized ticker list rejected

- **WHEN** a request to any of the four routes carries 101 `tickers` values
- **THEN** the response is HTTP 400 and the upstream data method is not invoked

### Requirement: Field lists are bounded and required

Every request to `/getField` or `/getBulk` SHALL carry between 1 and 100 `fields` values. Zero fields and more than 100 fields SHALL be rejected with HTTP 400 before any Bloomberg call.

#### Scenario: Fields within the cap

- **WHEN** a request to `/getBulk` carries 1 to 100 `fields` values
- **THEN** the request proceeds and the upstream data method is invoked with those fields

#### Scenario: Empty fields rejected

- **WHEN** a request to `/getField` carries no `fields` values
- **THEN** the response is HTTP 400 and the upstream data method is not invoked

#### Scenario: Oversized field list rejected

- **WHEN** a request to `/getField` carries 101 `fields` values
- **THEN** the response is HTTP 400 and the upstream data method is not invoked

### Requirement: Event type lists are bounded

Every request to `/getBar` or `/getTick` SHALL carry at most 10 `eventTypes` values. More than 10 SHALL be rejected with HTTP 400 before any Bloomberg call. Event type values themselves are not allowlisted by this capability.

#### Scenario: Event types within the cap

- **WHEN** a request to `/getBar` carries 10 or fewer `eventTypes` values
- **THEN** the request proceeds and the upstream data method is invoked

#### Scenario: Oversized event type list rejected

- **WHEN** a request to `/getTick` carries 11 `eventTypes` values
- **THEN** the response is HTTP 400 and the upstream data method is not invoked

### Requirement: RefData override keys are allowlisted

On `/getField` and `/getBulk`, every query parameter other than `tickers` and `fields` SHALL be a known key: an element key or canonical element name from `overrides.py`, a preserved internal key, or the override fieldId `DVD_Start_Dt`. Any other key SHALL be rejected with HTTP 400 before any Bloomberg call.

#### Scenario: Known override key still works

- **WHEN** a request to `/getField` carries `tickers`, `fields`, and `DVD_Start_Dt=20180101`
- **THEN** the request proceeds and the upstream data method receives the `DVD_Start_Dt` override

#### Scenario: Known element key still works

- **WHEN** a request to `/getBulk` carries `Per=W`
- **THEN** the request proceeds and `Per` is passed through to the upstream data method unchanged

#### Scenario: Unknown override key rejected

- **WHEN** a request to `/getField` carries a parameter that is not a known key, such as `NotARealField=1`
- **THEN** the response is HTTP 400 and the upstream data method is not invoked

### Requirement: Intraday parameter names are allowlisted

On `/getBar` and `/getTick`, every query parameter other than `tickers` and `eventTypes` SHALL be one of `start_datetime`, `end_datetime`, `interval`, `duration`, `tz`, `adjust`, or a known element key from `overrides.py`. Any other parameter name SHALL be rejected with HTTP 400 before any Bloomberg call.

#### Scenario: Known intraday parameters still work

- **WHEN** a request to `/getBar` carries `tickers`, `eventTypes`, `interval=5`, and `duration=3600`
- **THEN** the request proceeds and the upstream data method receives the converted integer values

#### Scenario: Unknown intraday parameter rejected

- **WHEN** a request to `/getTick` carries a parameter outside the allowed names, such as `foo=bar`
- **THEN** the response is HTTP 400 and the upstream data method is not invoked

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

### Requirement: Rejected requests never reach Bloomberg

A request SHALL be fully validated before the route invokes any `ApiBB` data method. Every validation failure on the four routes SHALL return HTTP 400 (not HTTP 200) with a message identifying the rejected input.

#### Scenario: Oversized request is rejected at HTTP 400

- **WHEN** a request to `/getBulk` carries 101 `tickers` values
- **THEN** the response status is HTTP 400 and the response body names the tickers input as the rejection reason

#### Scenario: Valid request after a rejection still works

- **WHEN** a valid `/getField` request follows a rejected oversized request
- **THEN** the valid request proceeds normally and the upstream data method is invoked for it
