## ADDED Requirements

### Requirement: Runtime dependencies carry no open critical Dependabot alerts

The versions resolved in the workspace lockfile for every runtime dependency SHALL have no open Dependabot alert of critical severity. A release or merge that leaves an open critical alert against a runtime dependency SHALL NOT be considered gate-passing.

#### Scenario: Critical alert against a locked runtime dependency

- **GIVEN** Dependabot reports an open critical-severity alert whose first patched version is newer than the version locked for that package
- **WHEN** a reviewer checks the lockfile against open critical alerts
- **THEN** the requirement fails until the locked version is at or above the first patched version and the alert no longer appears as open

#### Scenario: Only lower severities remain

- **GIVEN** every open Dependabot alert against runtime dependencies is high, medium, or low severity
- **WHEN** a reviewer checks the lockfile against open critical alerts
- **THEN** this requirement passes; lower-severity alerts do not block under this requirement
