## ADDED Requirements

### Requirement: Telegraf installed from a pinned release package
With the feature `monitoring`, Ansible SHALL install on Debian-family hosts the InfluxData release package of `telegraf` at the version pinned in the repository, for the host's architecture. It SHALL NOT add an InfluxData apt source. A failed install SHALL fail the run instead of being skipped silently.

#### Scenario: Ubuntu host with monitoring
- **WHEN** `machine apply` runs on an Ubuntu host with `monitoring` and `telegraf` is not installed
- **THEN** `telegraf` is installed at the pinned version and no InfluxData apt source is configured

#### Scenario: Pinned version raised
- **WHEN** the pinned version in the repository is raised and `machine apply` runs on a host with an older `telegraf`
- **THEN** `telegraf` is upgraded to the new pinned version

#### Scenario: Already at the pinned version
- **WHEN** `machine apply` runs on a host whose `telegraf` has the pinned version
- **THEN** nothing is downloaded and the install reports no change

#### Scenario: Install fails
- **WHEN** the release package cannot be downloaded and `telegraf` is not at the pinned version
- **THEN** the Ansible run fails and names the Telegraf install

### Requirement: Telegraf package signature is verified
Before installing the release package, Ansible SHALL verify its detached InfluxData signature against the signing key pinned in the repository. A package whose signature is missing or does not verify SHALL NOT be installed, and the run SHALL fail.

#### Scenario: Signature does not verify
- **WHEN** the downloaded package or its signature does not match the pinned key
- **THEN** `telegraf` is not installed or changed and the Ansible run fails

## REMOVED Requirements

### Requirement: Telegraf installed from the InfluxData source
**Reason**: The owner decided (2026-11-27) to stop depending on the InfluxData apt index. Its CDN serves `InRelease` and `Packages` from different publishes for days, so apt refreshes fail on hosts and in CI, and retries do not help.
**Migration**: Hosts that already have `/etc/apt/sources.list.d/influxdata.sources` and `/etc/apt/keyrings/influxdata-archive.asc` remove both by hand once (design Migration Plan). The installed `telegraf` package stays and is managed by the new requirement.
