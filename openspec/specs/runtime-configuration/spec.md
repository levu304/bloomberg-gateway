# runtime-configuration Specification

## Purpose

Defines how the gateway resolves its runtime environment from the `ENV` setting at startup: the default when `ENV` is absent, the fallback for unknown values, and the single behavior switch that `production` controls.

## Requirements

### Requirement: ENV defaults to development when unset or empty

The gateway SHALL resolve its runtime environment to `development` when `ENV` is unset or empty, and importing `app` or `blp1` SHALL NOT raise `KeyError` in that state.

#### Scenario: Import without ENV on a fresh clone
- **WHEN** `ENV` is unset, no `.env.development` file exists, and `app`/`blp1` are imported
- **THEN** the import succeeds and the resolved environment is `development`

#### Scenario: Empty ENV value
- **WHEN** `ENV` is set to an empty string
- **THEN** the resolved environment is `development`

### Requirement: Unknown ENV values fall back to development

A non-empty `ENV` value other than `production` SHALL resolve to `development` behavior. Startup SHALL NOT fail because of an unknown `ENV` value.

#### Scenario: Unknown ENV value
- **WHEN** `ENV` is set to an unrecognized value such as `staging` or a misspelled `productionn`
- **THEN** the resolved environment is `development` and startup proceeds without an `ENV` error

#### Scenario: Test environment value
- **WHEN** `ENV` is set to `test` by the test bootstrap
- **THEN** the resolved environment is `development` and imports succeed, as they did before this change

### Requirement: Production ENV preserves current behavior

Only the exact value `production` SHALL select production behavior: the Bloomberg host is `host.docker.internal` and the service entrypoint uses the waitress serving branch. Every other resolved value keeps the `localhost` host and the development serving branch.

#### Scenario: Production via Docker Compose
- **WHEN** `ENV=production` (as set in `docker-compose.yaml`)
- **THEN** `blp1` targets `host.docker.internal` and `app` resolves its environment to `production`

#### Scenario: Development host by default
- **WHEN** the resolved environment is `development`
- **THEN** `blp1` targets `localhost`

### Requirement: ENV is documented in a committed example file

The repository SHALL commit `Bloomberg_API/.env.example` documenting `ENV`, its recognized values (`development`, `production`, `test`), and that `development` is the default when `ENV` is unset. The README quickstart SHALL work without creating any env file.

#### Scenario: Fresh clone quickstart
- **WHEN** a developer clones the repository, syncs dependencies, installs `blpapi`, and runs the README command with `ENV` unset and no env file present
- **THEN** the service starts instead of crashing at import with `KeyError`
