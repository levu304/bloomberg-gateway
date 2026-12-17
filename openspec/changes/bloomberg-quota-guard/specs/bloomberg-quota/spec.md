# Spec Delta

## Purpose

Defines how the gateway detects upstream Bloomberg daily-quota exhaustion on its terminal seat, refuses further requests with HTTP 429 until the daily reset, and optionally admits requests against a configurable daily hit budget.

## ADDED Requirements

### Requirement: Upstream LIMIT responses surface as quota errors, not empty data

When Bloomberg returns a `responseError` whose category is `LIMIT` **and** whose subcategory/code identifies daily hit-quota exhaustion (the exhaustion codes are enumerated in `design.md` and confirmed by terminal-host capture; observed non-exhaustion limits such as `WORKFLOW_REVIEW_NEEDED`, code `-4002`, SHALL NOT count), on any request path (refdata, bulk, historical, BQL, field search, intraday/bar/tick, index variants) and in any delivery form (RESPONSE/PARTIAL_RESPONSE messages and REQUEST_FAILURE/REQUEST_STATUS messages), the gateway SHALL treat it as quota exhaustion. It SHALL NOT return the empty result or generic connection-error text used for other failures for that request. Classifier failures on malformed error payloads SHALL be logged and treated as non-quota errors.

#### Scenario: Daily limit reached on a refdata request
- **WHEN** Bloomberg returns a RESPONSE whose `responseError` category is `LIMIT` for a `/getField` request
- **THEN** the route responds with the quota refusal (HTTP 429) instead of HTTP 200 with `[]`

#### Scenario: Daily limit reached on an intraday request
- **WHEN** an intraday bar/tick request receives a `responseError` with category `LIMIT`
- **THEN** the route responds with the quota refusal instead of an empty success result

#### Scenario: Non-quota responseError keeps existing behavior
- **WHEN** Bloomberg returns a `responseError` whose category is not `LIMIT`, or whose category is `LIMIT` with a non-exhaustion subcategory/code (e.g. `WORKFLOW_REVIEW_NEEDED`, code `-4002`)
- **THEN** handling follows the pre-existing behavior for that path (no breaker trip)

#### Scenario: Daily limit delivered as REQUEST_FAILURE trips the breaker
- **WHEN** Bloomberg delivers a daily-exhaustion `responseError` inside a `REQUEST_FAILURE`/`REQUEST_STATUS` message on any path
- **THEN** the route responds with the quota refusal (HTTP 429) instead of the generic failure text or empty result for that path

### Requirement: Tripped breaker hard-refuses all routes until daily reset

The first upstream `LIMIT` response SHALL trip a per-process breaker. While tripped, every route SHALL refuse with HTTP 429 and a structured JSON body naming the quota error and the next daily reset, without leasing a session or sending a Bloomberg request. The breaker SHALL clear automatically at the next process-local midnight.

#### Scenario: Request rejected while breaker is tripped
- **WHEN** the breaker is tripped and a client calls any route, including weight-0 routes such as field search
- **THEN** the route returns HTTP 429 with the structured quota body and no Bloomberg request is sent

#### Scenario: Breaker clears at daily reset without restart
- **WHEN** the process-local date advances past midnight after a trip, with no process restart
- **THEN** the next request is admitted normally and the breaker is clear

### Requirement: Configured daily hit budget admits by estimated weight

When a positive daily hit budget is configured, each admitted request SHALL consume its estimated hit weight for that local day: refdata/index-field tickers × fields; historical tickers × fields × estimated periods in range (periodicity from the `periodicitySelection` route parameter, defaulting to daily); bulk tickers × fields. Duplicates count as supplied. A request whose weight exceeds the remaining budget SHALL be refused with HTTP 429 before any session lease. Intraday, BQL, field-search, and index-member requests carry weight 0. Input validation SHALL precede admission on every weighted route, including historical routes: malformed input (empty tickers/fields, unparseable dates) SHALL return the validation error, consume no budget, and SHALL NOT be masked by a quota refusal.

#### Scenario: Request fits remaining budget
- **WHEN** budget is configured and a refdata request for 2 tickers × 3 fields arrives with at least 6 hits remaining
- **THEN** the request is admitted and 6 hits are consumed for that day

#### Scenario: Request exceeds remaining budget
- **WHEN** a request's weight exceeds the remaining daily budget
- **THEN** the route returns HTTP 429, no session is leased, no Bloomberg request is sent, and the budget is unchanged

#### Scenario: Budget resets at daily reset
- **WHEN** the process-local date advances past midnight
- **THEN** consumed hits reset to zero for the new day

### Requirement: Budget setting falls back to breaker-only mode

The daily hit budget SHALL be configured by environment. When the setting is unset, empty, non-numeric, or non-positive, admission counting SHALL be disabled (breaker-only mode) and startup SHALL NOT fail. The setting, its default-off behavior, and the `WAPI<GO>` procedure for sizing it SHALL be documented in `Bloomberg_API/.env.example`.

#### Scenario: Budget unset
- **WHEN** the budget setting is unset and the breaker is clear
- **THEN** requests are admitted without hit counting

#### Scenario: Invalid budget value
- **WHEN** the budget setting is set to a non-numeric or non-positive value
- **THEN** the gateway starts in breaker-only mode with no configuration error

#### Scenario: Invalid historical input is rejected before admission
- **WHEN** a budget is configured and a historical request carries unparseable dates or empty tickers/fields — including while the breaker is tripped
- **THEN** the route returns the validation error, no budget is consumed, and no quota refusal masks the validation failure

### Requirement: Disabled guard restores legacy LIMIT handling

When `BLOOMBERG_QUOTA_GUARD_ENABLED=off`, the gateway SHALL bypass admission, tripping, and HTTP 429 mapping, and SHALL restore pre-guard handling of LIMIT responses on every path: no quota raise, no session-pool invalidation solely because a LIMIT response arrived, and intraday requests keep the legacy per-ticker skip behavior (successful tickers' data still returned).

#### Scenario: Disabled guard, intraday LIMIT keeps legacy partial behavior
- **WHEN** the guard is disabled and one intraday ticker returns a daily-exhaustion LIMIT while another succeeds
- **THEN** the route returns the successful ticker's data (HTTP 200) and the breaker remains clear

#### Scenario: Disabled guard, refdata LIMIT keeps legacy behavior
- **WHEN** the guard is disabled and a refdata request returns a daily-exhaustion LIMIT
- **THEN** the route responds as it did before the guard existed (legacy empty/generic result, HTTP 200) and the pooled session is not discarded for the LIMIT alone

### Requirement: Quota state is in-memory and per-process

Breaker state and consumed hits SHALL be held in memory of the serving process and SHALL reset on process restart. After a restart before the daily reset, the breaker SHALL be clear and consumed hits SHALL be zero; safety at the seat limit is re-established by the next upstream `LIMIT` response tripping the breaker again.

#### Scenario: Restart clears quota state
- **WHEN** the process restarts after the breaker tripped, before midnight
- **THEN** requests are admitted again until either the budget or the next upstream `LIMIT` response stops them

### Requirement: Refused requests spend no pool slot

A request refused by the breaker or by the daily budget SHALL NOT lease a session-pool slot and SHALL NOT create a Bloomberg session.

#### Scenario: Refusal with pool capacity available
- **WHEN** a request is quota-refused while pool slots are idle
- **THEN** pool idle/leased counts are unchanged after the refusal
