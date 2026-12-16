# Spec Delta

## ADDED Requirements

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

## MODIFIED Requirements

### Requirement: Gate is a single command surface

The same checks that CI runs SHALL be runnable locally from the repository root with the workspace environment, and a local run SHALL not require network access beyond the already-synced environment.

#### Scenario: Developer runs the gate locally

- **GIVEN** a developer has run the workspace dependency sync
- **WHEN** the developer runs the documented local gate command
- **THEN** lint, formatting, type checking, static analysis (pyscn), and tests execute and report the same pass/fail outcome as CI for the same commit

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
