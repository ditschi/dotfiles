# tests-and-ci Specification

## Purpose
Defines the local test commands, the CI jobs and what is deliberately left out of CI.

## Requirements

### Requirement: Local test commands
The repository SHALL offer `uvx nox` (compile, unit tests, Ansible syntax and lint, Docker smoke), `pytest tests/unit` (CLI logic, git config, host configs, packages, update and env), Docker integration tests per context and device, and APT and Ansible idempotence tests (`-m apt`, `-m apt_gnome`).

#### Scenario: Running the unit tests
- **WHEN** a user runs `pytest tests/unit`
- **THEN** the unit tests run without Docker

#### Scenario: Docker tests on a TLS-intercepting host
- **WHEN** a user runs `DOTFILES_TEST_INSECURE_TLS=1 uvx nox -s docker`
- **THEN** the test image and containers skip TLS verification

#### Scenario: Docker tests on a work machine
- **WHEN** the host is a work machine and the variable is not set
- **THEN** the test image and containers skip TLS verification

#### Scenario: Work machine opts out
- **WHEN** the host is a work machine and `DOTFILES_TEST_INSECURE_TLS=0` is set
- **THEN** the test image and containers verify TLS as usual

#### Scenario: Default verification
- **WHEN** the host is not a work machine and the variable is not set
- **THEN** the test image and containers verify TLS as usual

#### Scenario: Insecure TLS for intercepting hosts
- **WHEN** `DOTFILES_TEST_INSECURE_TLS=1` is set, or the host is a work machine and the variable is unset
- **THEN** the Docker tests skip TLS verification in the test image and containers only

#### Scenario: Explicit override
- **WHEN** `DOTFILES_TEST_INSECURE_TLS` is `0` or `1`
- **THEN** it overrides the default, which is off outside work machines

### Requirement: CI jobs
The CI workflow `verify.yml` SHALL run the unit tests and Ansible syntax on amd64 and arm, a Docker profile matrix, a clean install, APT runs, `pre-commit`, `ansible-lint` and host YAML validation on relevant changes.

#### Scenario: Push with relevant changes
- **WHEN** a push changes files covered by a job
- **THEN** that job runs

### Requirement: Pinned Telegraf version raised by pull requests
The repository SHALL configure an automated dependency bot that opens a pull request when a newer Telegraf release than the pinned version is published. The CI APT jobs SHALL install that version on the pull request before it is merged.

#### Scenario: New Telegraf release
- **WHEN** InfluxData publishes a Telegraf release newer than the pinned version
- **THEN** a pull request raises the pin, and the APT jobs on it install and check the new version

### Requirement: mise tool versions raised by pull requests
A scheduled repository workflow, also startable by hand, SHALL regenerate the mise lockfile for every group fragment and the platforms linux-x64 and linux-arm64, re-resolving open version requests such as `latest` and `lts` to releases at least 3 days old. When the lockfile or its sidecars change, it SHALL open one pull request, or update the open one, listing the version changes. It SHALL NOT change the tool fragments.

#### Scenario: Newer release of a tool declared as latest
- **WHEN** a tool declared as `latest` has a release newer than its locked version, published at least 3 days ago, and the workflow runs
- **THEN** a pull request updates the lockfile to that release for linux-x64 and linux-arm64, and its description names the tool with the old and the new version

#### Scenario: Release younger than 3 days
- **WHEN** the only newer release of a tool was published less than 3 days ago and the workflow runs
- **THEN** the lockfile keeps the locked version of that tool

#### Scenario: Nothing new
- **WHEN** no tool has a newer matching release and the workflow runs
- **THEN** no pull request is opened and no branch is pushed

#### Scenario: Pull request already open
- **WHEN** an earlier pull request of the workflow is still open and the workflow finds new versions
- **THEN** that pull request is updated and no second one is opened

#### Scenario: Tool held at an exact version
- **WHEN** a fragment pins a tool to an exact version, such as `bitwarden = "2026.8.0"`
- **THEN** the lockfile keeps that version and the fragment is unchanged

#### Scenario: Stale lock entries
- **WHEN** the lockfile or its sidecar directories hold entries that the current fragments no longer reference
- **THEN** the pull request removes them

#### Scenario: pipx tool with a Python minor
- **WHEN** the workflow regenerates the lock for a `pipx:` tool that names Python 3.14
- **THEN** its locked dependency graph still covers only Python 3.14

### Requirement: Lock update workflow token scope
The workflow SHALL run only on its schedule and on a manual start. The steps that resolve or download tool versions SHALL run with a read-only repository token. Only steps that do not run mise SHALL be able to push the branch or write the pull request, using a token that starts the CI workflow on that pull request.

#### Scenario: Token while resolving versions
- **WHEN** the workflow resolves tool versions
- **THEN** the token available to that job cannot push to the repository or write pull requests

#### Scenario: CI on the pull request
- **WHEN** the workflow opens or updates its pull request
- **THEN** the `verify.yml` jobs run on it like on any other pull request

### Requirement: Locked tools installed in CI
The CI workflow `verify.yml` SHALL install every tool of every group fragment from the lockfile on amd64 and on arm64 when the lockfile, its sidecars, a tool fragment, the mise version in `bootstrap` or the job's own setup change, and SHALL fail when a tool cannot be installed or does not match its locked checksum.

#### Scenario: Lock update pull request
- **WHEN** a pull request changes the lockfile
- **THEN** the tools are installed from it on amd64 and arm64 and the job fails if any install fails

#### Scenario: Unrelated change
- **WHEN** a push changes none of the lockfile, its sidecars, the tool fragments, the mise version or the job's setup
- **THEN** the install job does not run

### Requirement: Not covered by CI
The following SHALL be deliberately left out of CI: real Raspberry Pi hardware, Kerberos against the work KDC, a Cosmic session, a real `bw login` with 2FA, and a real Influx instance.

#### Scenario: Reviewing CI coverage
- **WHEN** a change touches one of these areas
- **THEN** it is verified manually, not by CI
