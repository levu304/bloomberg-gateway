# Spec Delta

## MODIFIED Requirements

### Requirement: Coverage floor applies to the terminal-independent surface

Test coverage SHALL be measured and SHALL fail the gate below 70% line coverage over the measured surface. A module SHALL leave the coverage omit list in the change that adds its behavioral tests, provided the expanded surface stays at or above the floor. Every module remaining on the omit list SHALL carry a documented reason and exit criterion in the coverage configuration.

#### Scenario: Coverage below floor

- **WHEN** the measured surface drops below 70% line coverage
- **THEN** the gate fails and reports the measured percentage

#### Scenario: Module gains behavioral tests

- **WHEN** behavioral tests for a previously omitted module land and including it keeps the expanded surface at or above 70%
- **THEN** the same change removes that module from the omit list and the gate fails below 70% on the expanded surface
- **WHEN** including a newly tested module would drop the expanded surface below 70%
- **THEN** the module stays omitted with its projected coverage, reason, and exit criterion documented for a later ratchet step

#### Scenario: Remaining omit entry

- **WHEN** a reviewer inspects the coverage configuration
- **THEN** every remaining omit entry names the reason it is excluded and the criterion for its removal, and no entry is excluded without one

#### Scenario: New testable module

- **WHEN** a module that can be exercised without a live Bloomberg session is added
- **THEN** it is included in the measured surface once tests exist for it, and excluding it requires a documented reason

## ADDED Requirements

### Requirement: Behavioral tests cover event and session failure paths

The test suite SHALL include behavioral tests that drive Bloomberg session/event code with scripted fake events and assert outcomes for timeout, partial-then-complete response, and session-start failure paths, without a live Bloomberg terminal.

#### Scenario: Repeated timeouts terminate event receiving

- **WHEN** scripted events time out consecutively beyond the configured bound
- **THEN** event receiving terminates without hanging and the test completes

#### Scenario: Partial response followed by final response

- **WHEN** scripted events deliver a partial response and then a final response
- **THEN** payloads from both events are collected and receiving stops after the final response

#### Scenario: Session start failure

- **WHEN** the fake session refuses to start or raises on start
- **THEN** the caller receives a connection error and no live terminal is contacted

### Requirement: Behavioral tests pin core data-shaping behavior

The test suite SHALL include behavioral tests asserting how scripted Bloomberg responses are shaped into rows and reports: historical rows carry ticker, date, and field values; stock-report filtering admits only qualifying instruments and bonds.

#### Scenario: Historical response shaping

- **WHEN** a scripted historical response contains security data with dated field values
- **THEN** the result rows carry the ticker, date, and field values from the scripted response

#### Scenario: Stock-report filtering

- **WHEN** scripted field data contains active equities, preliminary equities, null-status bonds, and inactive equities
- **THEN** only the active equities, preliminary equities, and null-status bonds qualify for the report

#### Scenario: Argument forwarding to the Bloomberg client

- **WHEN** a wrapper method is called with tickers and fields
- **THEN** the underlying client receives exactly those tickers and fields

### Requirement: Known-bug pins are marked and production behavior is unchanged

A test that pins current behavior contradicting the intended contract SHALL reference the tracking issue for that bug in the test. This change SHALL NOT change production behavior to make a pin pass.

#### Scenario: Reviewer finds a known-bug pin

- **WHEN** a reviewer inspects a test whose expected output encodes a known bug
- **THEN** the test names the tracking issue and the production diff for this change is empty for that behavior
