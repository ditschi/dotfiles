## ADDED Requirements

### Requirement: Pinned Telegraf version raised by pull requests
The repository SHALL configure an automated dependency bot that opens a pull request when a newer Telegraf release than the pinned version is published. The CI APT jobs SHALL install that version on the pull request before it is merged.

#### Scenario: New Telegraf release
- **WHEN** InfluxData publishes a Telegraf release newer than the pinned version
- **THEN** a pull request raises the pin, and the APT jobs on it install and check the new version
