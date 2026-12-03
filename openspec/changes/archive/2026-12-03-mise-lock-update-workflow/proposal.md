# Proposal

## Why

The owner decided on 2026-11-28 (archived change `2026-11-29-telegraf-pinned-deb`, decision "mise tool versions are a separate change") that mise tool versions are raised through their lockfile by a scheduled GitHub workflow that runs `mise lock` and opens a pull request. The real pins are in `home/core/.config/mise/mise.lock` and its `locks/` sidecars, which only `mise lock` regenerates. The hosted Renovate app cannot run it, so `renovate.json` turns Renovate's `mise` manager off.

Today the lock only moves when the owner runs `mise lock` by hand, so tools that are declared as `latest` keep their locked version until then. A weekly pull request keeps them current and still lets every version change be reviewed and tested before hosts install it (owner decision, 2026-12-03).

## What Changes

- New workflow `.github/workflows/mise-lock.yml`, triggered by a schedule and by `workflow_dispatch` only.
- It installs mise at the version pinned in `bootstrap`, assembles a mise config from every group fragment (`home/*/.config/mise/conf.d/*.toml`) plus `home/core/.config/mise/config.toml`, and runs `mise lock --global --bump --minimum-release-age 3d --platform linux-x64,linux-arm64` (the documented command in `docs/tools.md` plus `--bump`, which re-resolves `latest`/`lts` and never changes exact versions or fragments, and a 3-day release age). It then removes lock entries and sidecar directories that no fragment references any more.
- When `mise.lock` or `locks/` changed, it opens one pull request, or updates the open one, with the version changes in its description. When nothing changed it opens nothing.
- The explicit pin `bitwarden = "2026.8.0"` and the Python minor of `pipx:` tools stay as they are; the workflow never edits fragments.
- The job that runs mise (and so resolves upstream packages) has a read-only token. A separate job that runs no mise writes the branch and the pull request with a short-lived GitHub App token, so `verify.yml` runs on the pull request.
- New `verify.yml` job that installs every locked tool on amd64 and arm64 when the lock, its sidecars or a fragment change.
- `docs/tools.md` names the workflow next to the manual `mise lock` command.

Not part of this change: Renovate handling of mise itself (`MISE_VERSION` in `bootstrap`), new lock platforms, and any change to how hosts install from the lock.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `tests-and-ci`: new requirements "mise tool versions raised by pull requests" (next to the existing "Pinned Telegraf version raised by pull requests"), "Lock update workflow token scope" and "Locked tools installed in CI".

`user-tools` ("Versions are pinned by one lockfile") is unchanged: the workflow only proposes a commit that updates the lockfile. Profiles: none directly. Every host and profile gets the new versions once a pull request is merged, through the usual tool install of `machine update` (spec `update-flow`, "Tool lockfile changed").

## Where the change is made

In the current checkout `/home/ditschi/dotfiles/.claude/worktrees/frosty-bose-1e7b0d` (branch `claude/vibrant-hofstadter-e9442d`). It is not the live checkout (`machine repo` prints `/home/ditschi/dotfiles`), and AGENTS.md says to stay in a checkout that is not live rather than create another worktree. The change touches only `.github/workflows/`, a CI helper in `scripts/`, `docs/`, `tests/` and `openspec/`, which cannot affect the host's shell or tools; the lock itself changes only through the pull requests the workflow opens later.

## Impact

- New: `.github/workflows/mise-lock.yml`, `scripts/mise-ci-config` (scratch mise config for CI), possibly a lock pruning script with unit tests (task 1.3).
- Changed: `.github/workflows/verify.yml`, `docs/tools.md`, `docs/testing.md`, `openspec/specs/tests-and-ci/spec.md` through the delta.
- GitHub: a private GitHub App installed on this repository, with its ID as a repository variable and its private key as a secret (owner step).
- Hosts: after a merged pull request, the background update (`machine update --auto`) installs the new tool versions on every host, as for a hand-made lock commit.
