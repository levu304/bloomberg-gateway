## MODIFIED Requirements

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
