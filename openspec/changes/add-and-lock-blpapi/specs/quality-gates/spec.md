# Spec Delta

## MODIFIED Requirements

### Requirement: Syntax errors and undefined names are caught without a Bloomberg terminal

All first-party Python modules SHALL be importable and type-checkable with `blpapi` installed from the workspace lockfile, without Bloomberg credentials and without a live Bloomberg session, using a test-time fake module injected before any real `blpapi` import and the types shipped in the installed `blpapi` package (no committed type stub).

#### Scenario: CI runner without Bloomberg access

- **GIVEN** a clean CI runner with network access to the package indexes but no Bloomberg credentials or terminal
- **WHEN** the workspace sync, type check, and test suite run
- **THEN** sync installs the locked `blpapi` wheel from Bloomberg's index, and the type check and tests complete using the fake module without contacting a Bloomberg session

#### Scenario: App import under test

- **GIVEN** the fake `blpapi` module and `ENV` set by the test environment
- **WHEN** the test suite imports the Flask application
- **THEN** the import succeeds and the route table is available for assertions

## ADDED Requirements

### Requirement: blpapi element accessors use installed-package types

First-party `blpapi` element accessors SHALL pass `blpapi.Name` values (never bare `str`) where the installed types declare `Name`, including loops over field names. Every `CorrelationId` SHALL be checked for `None` before `.value()` is called. Market-data ticks SHALL keep flowing when a subscription-data message carries no correlation id: the yielded row reports `TICKER` as `None` instead of raising.

#### Scenario: DataLoss message without a correlation id

- **GIVEN** a `DataLoss` message with no correlation id
- **WHEN** the message is classified
- **THEN** handling completes without raising and the returned string reports the lost topic as `None`

#### Scenario: Market-data message without a correlation id

- **GIVEN** a subscription-data message with no correlation id but a non-null requested field
- **WHEN** `get_market_data` processes the message
- **THEN** it yields the row with `TICKER` as `None`, without raising or silently dropping the tick

### Requirement: blpapi version is locked in the workspace lockfile

The workspace SHALL declare `blpapi` at one exact version in the `Bloomberg_API` dependencies, sourced from Bloomberg's public package index through an explicit index, and SHALL record that version in `uv.lock`. The Docker image SHALL install `blpapi` only from `uv.lock` through the locked sync, with no separate package-install step and no version pin outside the lockfile.

#### Scenario: Locked sync installs blpapi

- **WHEN** a developer or CI runs the locked workspace sync
- **THEN** the pinned `blpapi` version is installed from Bloomberg's index exactly as recorded in `uv.lock`

#### Scenario: blpapi upgrade is a lockfile change

- **WHEN** a contributor upgrades `blpapi`
- **THEN** the new version appears as an explicit dependency-pin and lockfile change, and no second pin elsewhere in the repository needs updating

#### Scenario: Docker image installs blpapi from the lockfile

- **WHEN** the Docker image is built and the container starts
- **THEN** the application imports the real locked `blpapi` package installed by the locked sync

### Requirement: Supported Python floor is 3.10

The workspace SHALL support Python >=3.10,<3.12 only, because the locked `blpapi` version requires Python >=3.10 and the locked `pandas`/`aiohttp` wheels exist only for CPython 3.10/3.11. The quality gate SHALL run on the oldest supported version (3.10) and on the newest supported version, and a failure on either SHALL fail the gate.

#### Scenario: Sync under Python 3.9 is rejected

- **WHEN** a developer runs the locked workspace sync under Python 3.9
- **THEN** resolution fails because the workspace requires Python >=3.10,<3.12

#### Scenario: Sync under Python 3.12 is rejected

- **WHEN** a developer runs the locked workspace sync under Python 3.12
- **THEN** resolution fails because the workspace requires Python >=3.10,<3.12

#### Scenario: Gate covers the oldest supported version

- **WHEN** a pull request is gated
- **THEN** the gate runs under Python 3.10 as the oldest supported version in addition to the newest supported version
