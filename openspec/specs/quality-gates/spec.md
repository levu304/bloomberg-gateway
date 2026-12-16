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
- **THEN** lint, formatting, type checking, and tests execute and report the same pass/fail outcome as CI for the same commit

### Requirement: Syntax errors and undefined names are caught without a Bloomberg terminal

All first-party Python modules SHALL be importable and type-checkable without `blpapi` installed and without Bloomberg credentials, using a test-time fake module and a committed type stub.

#### Scenario: CI runner without Bloomberg access
- **GIVEN** a clean CI runner with no Bloomberg package index access
- **WHEN** the type check and test suite run
- **THEN** they complete without installing `blpapi` and without network calls to Bloomberg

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

Test coverage SHALL be measured and SHALL fail the gate below 70% for the modules that can be exercised without `blpapi`; `blpapi`-dependent modules SHALL be excluded from the measured surface and that exclusion SHALL be documented.

#### Scenario: Coverage below floor
- **WHEN** the measured surface drops below 70% line coverage
- **THEN** the gate fails and reports the measured percentage

#### Scenario: New testable module
- **WHEN** a module that does not import `blpapi` is added
- **THEN** it is included in the measured surface once tests exist for it, and excluding it requires a documented reason

### Requirement: Commits run the gate locally

A commit hook SHALL run lint, formatting, type checking, and tests, and SHALL block the commit when any of them fail.

#### Scenario: Commit with failing test
- **WHEN** a developer commits with a failing test in the suite
- **THEN** the commit is rejected and the failing test is named

#### Scenario: Bypass
- **WHEN** a developer bypasses the hook
- **THEN** CI still runs the full gate on the pushed commit and fails it

### Requirement: Gate runs on every supported Python version

The gate SHALL run on the oldest and the newest Python versions the workspace supports, and a failure on either SHALL fail the workflow.

#### Scenario: Version-specific failure
- **WHEN** the code passes on the newest supported version but fails on the oldest
- **THEN** the workflow fails and the failing version is visible in the job matrix

### Requirement: Formatting is enforced, not advisory

Formatting SHALL be checked, not merely suggested, and the repository SHALL be formatted to the configured style before the gate is enabled.

#### Scenario: Unformatted code
- **WHEN** a change contains code that does not match the configured formatter output
- **THEN** the gate fails and the diff to apply is reported
