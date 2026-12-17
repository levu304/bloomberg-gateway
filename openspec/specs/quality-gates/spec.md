# quality-gates Specification

## Purpose

Defines the repository's enforceable quality bar: what must pass locally before a commit and in CI before a pull request merges, on which Python versions, and how checks stay independent of a live Bloomberg terminal.

## Requirements

### Requirement: Pull requests are gated

Every pull request and every push to `main` SHALL run the full quality gate, and a failing gate SHALL block merge and fail the workflow.

#### Scenario: Pull request with a lint violation
- **WHEN** a pull request introduces code that violates the lint ruleset
- **THEN** the CI workflow fails and reports the offending file and rule

#### Scenario: Push to main
- **WHEN** a commit lands on `main`
- **THEN** the same CI workflow runs against that commit

### Requirement: Gate is a single command surface

The same checks that CI runs SHALL be runnable locally from the repository root with the workspace environment, and a local run SHALL not require network access beyond the already-synced environment.

#### Scenario: Developer runs the gate locally

- **GIVEN** a developer has run the workspace dependency sync
- **WHEN** the developer runs the documented local gate command
- **THEN** lint, formatting, type checking, static analysis (pyscn), and tests execute and report the same pass/fail outcome as CI for the same commit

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

### Requirement: Type checking is strict for all first-party code

The type check SHALL run in strict mode over every first-party module, including the `blpapi`-dependent modules, and SHALL fail on untyped definitions, missing annotations, and unchecked `Any` propagation.

#### Scenario: New untyped function
- **WHEN** a contributor adds a function without parameter and return annotations
- **THEN** the type check fails and names the function

#### Scenario: Deliberate suppression
- **WHEN** a module needs an escape hatch for a third-party gap
- **THEN** the suppression is explicit at the narrowest scope and the rest of the module stays checked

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

### Requirement: Commits run the gate locally

A commit hook SHALL run lint, formatting, type checking, static analysis (pyscn), and tests, and SHALL block the commit when any of them fail.

#### Scenario: Commit with failing test

- **WHEN** a developer commits with a failing test in the suite
- **THEN** the commit is rejected and the failing test is named

#### Scenario: Bypass

- **WHEN** a developer bypasses the hook
- **THEN** CI still runs the full gate on the pushed commit and fails it

### Requirement: Gate runs on every supported Python version

The gate SHALL run on the oldest and the newest Python versions the workspace supports, and a failure on either SHALL fail the workflow. Static analysis (pyscn) MAY run once per workflow instead of once per matrix version, because it analyzes source code with a version-independent parser and its result does not depend on the matrix Python version; a pyscn failure SHALL still fail the workflow.

#### Scenario: Version-specific failure

- **WHEN** the code passes on the newest supported version but fails on the oldest
- **THEN** the workflow fails and the failing version is visible in the job matrix

#### Scenario: Static analysis failure

- **WHEN** pyscn reports a finding beyond thresholds and outside the baseline
- **THEN** the workflow fails, whether or not any matrix version job failed

### Requirement: Formatting is enforced, not advisory

Formatting SHALL be checked, not merely suggested, and the repository SHALL be formatted to the configured style before the gate is enabled.

#### Scenario: Unformatted code
- **WHEN** a change contains code that does not match the configured formatter output
- **THEN** the gate fails and the diff to apply is reported

### Requirement: Static analysis gates complexity, dead code, and dependency cycles

The gate SHALL run pyscn static analysis over all first-party Python code (`Bloomberg_API`, `Handle_BB_API`, `tests`). Complexity, dead code, and dependency findings beyond the configured thresholds and outside the documented baseline SHALL fail the gate and report the file, symbol, analysis, and measured value. Clone and class-design (CBO/LCOM) findings do not fail the gate in pyscn 1.33.4 and SHALL NOT be represented as gated.

#### Scenario: New overly complex function

- **WHEN** a pull request adds a function whose complexity exceeds the configured maximum
- **THEN** the gate fails and names the function and its measured complexity

#### Scenario: New circular dependency

- **WHEN** a pull request introduces a circular import between first-party modules
- **THEN** the gate fails and reports the dependency cycle

#### Scenario: Duplicated logic copied into a new module

- **WHEN** a pull request adds code that duplicates existing first-party code beyond the configured clone threshold
- **THEN** the gate reports the cloned fragments; the run does not fail on clones alone in pyscn 1.33.4

### Requirement: Legacy findings are baselined with reasons and exit criteria

Findings that exist in legacy code at adoption time SHALL be handled through an explicit baseline: each module excluded from an analysis, and each threshold relaxed to accommodate existing code, SHALL carry a documented reason and exit criterion in the committed configuration. The gate SHALL fail on gated-analysis findings beyond the baseline, including new findings of a type that legacy code still carries.

#### Scenario: Reviewer inspects a baseline entry

- **WHEN** a reviewer inspects a module exclusion or relaxed threshold in the pyscn configuration
- **THEN** the entry names the reason it is excluded or relaxed and the criterion for its removal, and no entry exists without one

#### Scenario: New finding beyond a legacy baseline

- **WHEN** legacy code remains baselined for a finding type and a pull request introduces a new finding of that type in non-baselined code
- **THEN** the gate fails on the new finding

#### Scenario: Baseline entry expires

- **WHEN** the exit criterion for a baseline entry is met (for example, the excluded duplicate module is deleted)
- **THEN** the same change removes the baseline entry and the gate enforces the analysis on that module

### Requirement: pyscn version is pinned

The gate SHALL run a single pinned pyscn version installed from the workspace lockfile. The gate SHALL NOT fetch a floating `latest` version at run time in CI or locally.

#### Scenario: Tool upgrade

- **WHEN** a contributor upgrades pyscn
- **THEN** the version change appears as an explicit lockfile change in the pull request, and the gate outcome is attributable to that version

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

### Requirement: Runtime dependencies carry no open critical Dependabot alerts

The versions resolved in the workspace lockfile for every runtime dependency SHALL have no open Dependabot alert of critical or high severity. A runtime dependency is a package installed by the locked workspace sync with the dev dependency group excluded (the production install). A release or merge that leaves an open critical or high alert against a runtime dependency SHALL NOT be considered gate-passing.

#### Scenario: Critical alert against a locked runtime dependency

- **GIVEN** Dependabot reports an open critical-severity alert whose first patched version is newer than the version locked for that package
- **WHEN** a reviewer checks the lockfile against open critical alerts
- **THEN** the requirement fails until the locked version is at or above the first patched version and the alert no longer appears as open

#### Scenario: High alert against a locked runtime dependency

- **GIVEN** Dependabot reports an open high-severity alert whose first patched version is newer than the version locked for that package
- **WHEN** a reviewer checks the lockfile against open high alerts
- **THEN** the requirement fails until the locked version is at or above the first patched version and the alert no longer appears as open

#### Scenario: High alert against a dev-only dependency

- **GIVEN** Dependabot reports an open high-severity alert against a package that is only installed through the dev dependency group (for example the Python <3.11 filelock lock entry, pulled in transitively by dev tooling) and is not installed by the production locked sync
- **WHEN** a reviewer checks the lockfile against open high alerts for runtime dependencies
- **THEN** this requirement passes; the alert does not block under this requirement and is tracked separately

#### Scenario: Only lower severities remain

- **GIVEN** every open Dependabot alert against runtime dependencies is medium or low severity
- **WHEN** a reviewer checks the lockfile against open critical and high alerts
- **THEN** this requirement passes; lower-severity alerts do not block under this requirement
