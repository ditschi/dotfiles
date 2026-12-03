# Design

## Context

See proposal.md - Why. What is there today:

- `roles/monitoring` copies the pinned key to `/etc/apt/keyrings/influxdata-archive.asc` and writes `/etc/apt/sources.list.d/influxdata.sources` (suite `stable` of `https://repos.influxdata.com/debian`). It runs `apt: update_cache: true` when the key or source changed or there is no `telegraf` candidate, then runs `apt: telegraf`. This follows the recorded decision "InfluxData apt source like the COSMIC PPA" in `archive/2026-10-29-telegraf-runs-reliably/design.md`, which this change replaces.
- `update_cache: true` refreshes every source, and the apt module fails on any failed index. Other tasks do this too: `workstation.yml` (Docker), and the roles `homelab_node`, `tailscale`, `niri_desktop` and `cosmic_desktop`. On a host that has the InfluxData source, a stale InfluxData index therefore fails those unrelated tasks as well.
- Observed on 2026-11-27, from the Cloudflare edge in Frankfurt (`cf-ray …-FRA`):
  - `InRelease` was dated 25 Nov 16:35 and listed `main/binary-amd64/Packages.gz` at 34093 bytes.
  - A GET of that file returned 33985 bytes: `cf-cache-status: HIT`, `age: 254042` (about 2.9 days), `last-modified` 23 Nov.
  - The uncompressed `Packages` (amd64) and `binary-arm64/Packages.gz` were stale as well; armhf was consistent.
  - Every index file is sent with `Cache-Control: public, max-age=31536000`.
  - A request with `Cache-Control: no-cache` still got the stale HIT, while a URL with a query string got the fresh file.
  - The `Release` file has no `Acquire-By-Hash: yes`, and `by-hash/SHA256/<hash>` and `by-hash/MD5Sum/<hash>` return 404.
- `apt-get update` restricted to the InfluxData source fails on this laptop the same way. Its lists are still the 23 Nov ones (169065 bytes for amd64 `Packages`), so it has not refreshed this source since the 25 Nov publish.
- CI: the APT jobs run in fresh containers with no apt proxy (`APT_CACHE` is off under `CI`), and HTTPS sources go direct. A fresh container has no older list to fall back on, so a failed InfluxData index leaves no `telegraf` candidate and the install fails. GitHub runners reach different Cloudflare edges, which is why the same commit passes in one run and fails in a parallel one. The apt module's built-in `update_cache_retries` (5, with at most 12 s delay) cannot outlast a stale object that is days old.
- Hosts with `monitoring` (`machine/hosts/`):
  - `contabo` (server).
  - `ditschi-ThinkPad-L13-Yoga-Gen-2`: amd64; `telegraf 1.40.3-1` installed from the source, with candidate `1.40.4-1`; `influxdata.sources` present.
  - CI: `ci-rpi-zero` and `ci-home-laptop` (`tests/hosts/`).
  - `contabo` was not inspected in this session. It is assumed to have the same source and key files, since the role created them.
- The release packages are published under versioned, never-changing URLs, for example `https://dl.influxdata.com/telegraf/releases/telegraf_1.40.4-1_{amd64,arm64,armhf}.deb`, each with a detached `.deb.asc` signature. `gpgv` accepted the signature of `telegraf_1.40.4-1_armhf.deb` with the key in `files/influxdata-archive.asc` (signing subkey `AC10D7449F343ADCEFDDC2B6DA61C26A0585BD3B`). The GitHub release tag of `influxdata/telegraf` is `v1.40.4`.

## Goals / Non-Goals

**Goals:**
- `machine apply` on a `monitoring` host, and the CI APT jobs, no longer depend on the consistency of the InfluxData apt index.
- The integrity guarantee of the apt source stays: only packages signed with the pinned InfluxData key are installed.
- No other role's apt refresh can fail because of InfluxData.

**Non-Goals:**
- No retries or tolerated errors for apt refreshes in general.
- No change to fragments, output, service handling or the attention item.
- No automated removal of the old source from hosts (AGENTS.md "Existing host setups").
- No Renovate handling of `mise` tool versions (separate change, see Decisions).

## Decisions

### Install the pinned release package instead of using the apt source (owner decision, 2026-11-27)
The role installs `telegraf_<version>-1_<arch>.deb` from `dl.influxdata.com`. These files never change once published, so a stale edge copy can only be the right file. Without the apt source, no `apt update` on the host touches InfluxData.

Rejected by the owner:
- Keeping the apt source and falling back to the pinned package when there is no candidate: two install paths, and every other role's `update_cache` would still fail while the edge is stale.
- Only tolerating the failing index or retrying with a delay: a fresh CI container has no older list, and the stale object lasted for days.

Not possible: `Acquire::By-Hash`. The repository does not announce it and serves no `by-hash` files (404), so apt cannot use it, and forcing it makes every fetch fail.

Not chosen: dropping the InfluxData install from CI. The integration tests assert that `telegraf` is installed on the CI hosts, and the task forbids weakening them.

### Renovate raises the pinned version (owner decision, 2026-11-27)
A `renovate.json` at the repository root uses a regex custom manager on the pin in `ansible/roles/monitoring/defaults/main.yml` (datasource `github-releases`, package `influxdata/telegraf`, version taken from tag `v<version>`). Each Renovate pull request runs the CI APT jobs. They download, verify and install the new version, so a broken release or a wrong URL scheme shows up before merge. The `-1` Debian revision stays in the URL template. InfluxData has used `-1` for every release in the current index.

### Verify the detached signature against the pinned key (owner decision, 2026-11-28)
Before installing, `gpgv` checks `telegraf_<version>-1_<arch>.deb.asc` against `files/influxdata-archive.asc`. That gives the same guarantee as the signed apt source, and Renovate only has to change the version line. Rejected: a SHA256 per architecture in the defaults. Every bump would need three checksums by hand, and the hosted Renovate app cannot compute them.

### Renovate with its default managers plus the Telegraf manager (owner decision, 2026-11-28)
`renovate.json` extends Renovate's recommended configuration, so its default managers also open pull requests (for example GitHub Actions in `.github/workflows/`, `tests/requirements.txt` and `ansible/requirements.yml`). Renovate's `mise` manager is turned off, because mise versions are updated through their lockfile by a separate change (next decision). Rejected: enabling only the Telegraf manager.

### mise tool versions are a separate change (owner decision, 2026-11-28)
The real mise pins are in `home/core/.config/mise/mise.lock`, which only `mise lock` regenerates (spec `user-tools`, "Versions are pinned by one lockfile"). The hosted Renovate app cannot run it, and its `mise` manager would only bump explicit versions: today just `bitwarden = "2026.8.0"`, which is held back on purpose. A later change adds a scheduled GitHub workflow that runs `mise lock` and opens a pull request.

### Old source removed by hand on existing hosts (owner decision, 2026-11-28)
Two hosts have the InfluxData source. They are cleaned up once per the Migration Plan, and the role contains no cleanup code (AGENTS.md "Existing host setups").

## Assumptions

- The download, verification and install happen only when `dpkg-query -W -f='${db:Status-Status}|${Version}' telegraf` differs from `installed|<version>-1`. The status catches a removed package whose config files keep its version, and it reads `installed` for a held package too. This keeps a second apply at `changed=0` and avoids an 80–90 MB download on every run.
- The download uses a 120 s read timeout and up to 3 attempts. `get_url`'s default 10 s timed out on the 80–90 MB package in a local integration run, and released files never change, so a retry cannot mix versions.
- The architecture comes from `dpkg --print-architecture` (`amd64`, `arm64`, `armhf`), which matches InfluxData's file names and the architecture the source used to select. A host with another architecture fails with a clear message.
- The package is downloaded to a temporary directory with `get_url` and removed after the install. It is installed with `apt: deb:`, which resolves dependencies and allows the upgrade to a raised pin.
- `gpgv` is an apt dependency and installed on Ubuntu 24.04 and 26.04 (checked in the `ubuntu` images). It does not read armored keyrings, and `gnupg` is missing on Pi Zero hosts and containers, so the role ships the binary form `files/influxdata-archive.gpg` next to the reviewable `.asc`. A unit test checks that it is the `gpg --dearmor` output of the `.asc`.

## Risks / Trade-offs

- [Telegraf no longer gets security updates through unattended-upgrades] → Renovate opens a pull request for every release, and a merge plus `machine apply` rolls it out.
- [InfluxData changes the file naming or the Debian revision] → The Renovate pull request fails in the APT jobs before merge. The fix is one line in the defaults.
- [InfluxData key rotation] → Signature verification fails loudly and names Telegraf. The key file is updated as before.
- [Renovate not installed on the repository] → The pin simply stays. Nothing breaks, but updates need a manual bump.
- [The 80–90 MB download per CI APT job and per version change] → Same size as the `.deb` that apt downloaded before.

## Migration Plan

1. Merge the change and install the Renovate GitHub App on `ditschi/dotfiles` (owner).
2. On each host with `monitoring` (`ditschi-ThinkPad-L13-Yoga-Gen-2`, `contabo`), remove the old source by hand once:
   ```bash
   sudo rm -f /etc/apt/sources.list.d/influxdata.sources /etc/apt/keyrings/influxdata-archive.asc && sudo apt update
   ```
   Then run `machine apply`. It installs the pinned version over the installed one.
3. Put the same command in the role README, for any host that is restored from an old backup.

Rollback: revert the commit and run `machine apply`. The role re-adds the source, and the installed `telegraf` stays.
