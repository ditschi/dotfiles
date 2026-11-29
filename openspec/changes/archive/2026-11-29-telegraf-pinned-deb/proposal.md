# Proposal

## Why

`machine apply` and the CI APT jobs (`apt-rpi-zero (24.04)`, `apt-rpi-zero (26.04)`, `apt-home-laptop`) fail intermittently while refreshing apt with `File has unexpected size (33985 != 34093). Mirror sync in progress?` for `repos.influxdata.com`. The InfluxData repository is served through Cloudflare with `Cache-Control: max-age=31536000` on its mutable index files. After a publish, edge locations keep serving an old `Packages`/`Packages.gz` next to a new `InRelease` (and the reverse) for days. The repository publishes no `by-hash` files. apt rejects that mixed state, and retries cannot fix it, because the stale object stays in the edge cache. The owner decided (2026-11-27) to stop depending on the InfluxData apt index. Telegraf is installed from InfluxData's versioned release package at a pinned version, and the pin is raised by automated pull requests (Renovate).

## What Changes

- **BREAKING (host setup):** the role `monitoring` no longer adds the InfluxData apt source. It installs `telegraf` from `https://dl.influxdata.com/telegraf/releases/telegraf_<version>-1_<arch>.deb` at a version pinned in the role defaults. Before installing, it verifies the detached signature (`.deb.asc`) against the key already pinned in `files/influxdata-archive.asc`.
- When the installed version equals the pin, the role neither downloads nor reinstalls, so a second apply stays at `changed=0`.
- A failed download or a bad signature still fails the run and names the Telegraf install.
- Telegraf no longer updates through `apt upgrade` or unattended-upgrades. It changes only when the pin changes.
- A Renovate configuration raises the pinned version from the GitHub releases of `influxdata/telegraf`. The CI APT jobs validate each such pull request by installing the new version. Renovate's default managers are enabled as well; its `mise` manager is off, because mise versions get their own change.
- Hosts that already have the InfluxData source are cleaned up once by hand (design Migration Plan). No cleanup code is added.
- Docs and tests are updated: role README, `docs/features.md`, `docs/architecture.md`, unit and integration tests. The integration tests keep asserting that `telegraf` is installed, and also assert the pinned version and that the InfluxData apt source is absent.

## Capabilities

### New Capabilities
<!-- none -->

### Modified Capabilities
- `system-provisioning`: the requirement "Telegraf installed from the InfluxData source" is replaced by an install from the pinned, signature-checked release package without an apt source.
- `tests-and-ci`: adds automated pull requests that raise the pinned Telegraf version, validated by the CI APT jobs.

Affected profiles: hosts with the feature `monitoring` (private hosts by default; today `contabo`, `ditschi-ThinkPad-L13-Yoga-Gen-2`, and the CI hosts `ci-rpi-zero` and `ci-home-laptop`).

## Impact

- `ansible/roles/monitoring/` (defaults, tasks, template `influxdata.sources.j2` removed, README).
- `tests/unit/test_monitoring_role.py`, `tests/integration/test_host_yaml_install.py`, and the comment in `tests/integration/conftest.py`.
- New `renovate.json` at the repository root. The owner has to install the Renovate GitHub App on `ditschi/dotfiles`.
- `docs/features.md`, `docs/architecture.md`.
- Where: this change is planned and implemented in the checkout `.claude/worktrees/hungry-tesla-343270`. That checkout is not live (`machine repo` prints `/home/ditschi/dotfiles`), and per AGENTS.md a non-live checkout is used as is, with no further worktree. The change touches an Ansible role that a later `machine apply` runs on the host, so it must not be made in the live checkout.
