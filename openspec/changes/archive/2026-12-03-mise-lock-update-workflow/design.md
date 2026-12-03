# Design

## Context

See proposal.md - Why. What is there today:

- **Fragments.** Tools are declared per dotfile group in `home/<group>/.config/mise/conf.d/*.toml`: `core` (`00-git`, `10-shell`, `20-tools`), `claude`, `copilot`, `opencode`, `openspec`, `fonts`, `gnome-extensions`, `thunderbird`. All use `latest` (Node uses `lts`) except `bitwarden = "2026.8.0"`, held back because 2026.10.1 fails against the owner's Vaultwarden (comment in `20-tools.toml`, spec `secret-tools`). The pipx tool names its Python minor (`"pipx:gnome-extensions-cli" = { version = "latest", python = "3.14" }`), as the `user-tools` requirement "Python tools are locked for one Python minor" demands.
- **Global config.** `home/core/.config/mise/config.toml` holds only `[settings] lockfile = true`. On a host, `~/.config/mise/` is linked from the selected groups, and `mise.lock` there is a link into the repository, so mise writes through it.
- **Lock.** `home/core/.config/mise/mise.lock` (lockfile format 3, written by `mise lock`) pins every tool of every group for `linux-x64` and `linux-arm64`, including conda packages for `conda:git` and Python 3.14 for the pipx tool. npm and pipx tools keep their dependency graphs as sidecars in `home/core/.config/mise/locks/<backend-tool>/<version>/`. `locks/npm-anthropic-ai-claude-code/` holds two directories (`2.1.308` and `2.1.308~c130a719`); the lock references only `2.1.308~c130a719`.
- **How the owner regenerates it.** `docs/tools.md`: `mise lock --global --platform linux-x64,linux-arm64` after a fragment change. In `2026-10-30-pin-gext-python` the owner's session ran the equivalent in an isolated `HOME`/`MISE_DATA_DIR`/`MISE_CACHE_DIR`/`MISE_STATE_DIR` whose `mise.lock` and `locks/` linked into the worktree. mise kept the old entry beside the new one, so the stale `[[tools.…]]` block and its sidecar directory were removed by hand; a second `mise lock` was then byte-identical. Neither `machine_cli/mise_tools.py` nor `machine_cli/mise_check.py` runs `mise lock`; `mise_check` (pre-commit hook "mise tools are declared once") checks only the fragments (duplicates, Ansible packages, pipx Python minor). The lock is excluded from the formatting hooks.
- **`mise lock` options** (mise 2026.10.15 help): by default it keeps the locked versions and refreshes metadata; `--bump` re-resolves `latest`, `lts` and prefixes to the newest matching release, never edits config files, keeps exact versions, and fails if remote versions cannot be fetched. `--json` prints the version changes (`name`, `backend`, `old_versions`, `new_versions`) and prints `[]` for metadata-only refreshes. `--minimum-release-age` filters non-exact requests by release age. `--sidecars` lists the sidecar directories a lockfile references.
- **Reproduction outside a host** (task 1.1, 2026-12-03, mise 2026.10.15, isolated `HOME` and `MISE_*` dirs, config dir with links to every group fragment, copies of `mise.lock` and `locks/`). Links that point outside the config dir are untrusted until the checkout is in `MISE_TRUSTED_CONFIG_PATHS`. `mise lock --global --platform linux-x64,linux-arm64` without `--bump` kept every `[[tools.…]]` version, but the lock was not byte-identical: mise re-solves the conda dependencies of `conda:git` on each run and picked newer builds (for example `libcurl`, `zstd`, `ca-certificates`, `libnghttp2`), so the conda part of the lock changes whenever conda-forge publishes new builds, even without a tool version change. The same run deleted the unreferenced sidecar directory `locks/npm-anthropic-ai-claude-code/2.1.308` on its own. The run took about 8 minutes on this host, mostly slow downloads of the Python and uv archives that mise checksums.
- **`--bump` outside a host** (task 1.2, same setup, after 1.1). `mise lock --global --bump --minimum-release-age 3d --platform linux-x64,linux-arm64 --json` took 35 seconds and reported 17 version changes (among them `gh`, `node` 24.22.1 to 24.23.0 within `lts`, `uv`, `conda:git`, every npm tool). `bitwarden` stayed 2026.8.0 and was not listed. mise replaced each bumped `[[tools.…]]` entry instead of keeping the old one beside it, deleted the old sidecar directories, and left exactly the directories that `mise lock --global --sidecars` lists; the hand cleanup of `2026-10-30-pin-gext-python` is not needed with this mise version. Without a uv of at least 0.12.10 installed, mise skips the pipx dependency graph with the warning `pipx:gnome-extensions-cli dependency graph skipped: uv >= 0.12.10 is unavailable` and leaves the old sidecar; after `mise install uv` (the locked uv, into the scratch data dir) a second `mise lock --global --platform linux-x64,linux-arm64 --json` printed `[]` and changed nothing. The pipx sidecar `uv.lock` has `requires-python = "==3.14.*"` and no `resolution-markers`.
- **Scratch config via `scripts/mise-ci-config`** (task 2.1). With `MISE_CONFIG_DIR` pointing at the scratch dir, mise reads its `conf.d/`; when `MISE_GLOBAL_CONFIG_FILE` is also set, mise 2026.10.15 ignores `conf.d/`, sees no tools, and `mise lock --global` prunes all 27 entries from the lock ("Pruned 27 stale tool entries"). A broken config therefore empties the lock instead of failing.
- **mise version.** `bootstrap` pins `MISE_VERSION="${MISE_VERSION:-2026.10.17}"`, installed from `https://mise.run`. Hosts keep a mise that is already present; this host runs 2026.10.15.
- **CI today.** `verify.yml` runs on `push` and `pull_request`, uses tag-pinned actions (`actions/checkout@v4`, `dorny/paths-filter@v3`, …) and sets no `permissions:`. Every integration test sets `MACHINE_SKIP_TOOLS=1` (`tests/integration/conftest.py`, `test_host_yaml_install.py`, `test_checkout_location.py`), so no CI job installs tools from the lock; a broken lock entry would pass CI.
- **Repository settings** (GitHub API, 2026-11-30): public repository, default workflow token `read`, "Allow GitHub Actions to create and approve pull requests" off (`can_approve_pull_request_reviews: false`), auto-merge allowed, branches deleted on merge, `main` not protected.
- **Pull requests from `GITHUB_TOKEN`.** GitHub does not start workflows for events caused by `GITHUB_TOKEN` (except `workflow_dispatch` and `repository_dispatch`). A pull request opened or pushed with it gets no `push` or `pull_request` run of `verify.yml`. With the setting above off, `GITHUB_TOKEN` cannot open a pull request at all.
- **Hosts.** The workflow installs nothing on hosts. After a merge, `machine update` (also the background job every 6 hours) sees the changed lock and runs the tool install (spec `update-flow`, "Tool lockfile changed"); a failed tool install is reverted like a failed zsh check (`docs/update.md`). No host needs a manual step.
- **Renovate.** `renovate.json` extends `config:recommended` with `mise` disabled; its `github-actions` manager will also raise the actions that this workflow pins.

## Goals / Non-Goals

**Goals:**
- A weekly and manual lock refresh that produces exactly the lock a careful `mise lock --global --bump --minimum-release-age 3d --platform linux-x64,linux-arm64` on a host with every group would produce, with no stale entries.
- One reviewable pull request at a time, with the version changes listed.
- Hardened workflow: no untrusted trigger, deny-all default permissions, SHA-pinned actions, write access only in a job that runs no upstream code.

**Non-Goals:**
- No change to fragments, to the held `bitwarden` pin or to the lock platforms.
- No automatic merge; the owner merges each pull request.
- No Renovate manager for `MISE_VERSION` in `bootstrap`.
- No change to how hosts install from the lock.

## Decisions

### The lockfile stays the only pin (owner decision, 2026-11-28)
Versions change only through a commit that updates `mise.lock` (spec `user-tools`). The workflow proposes such a commit as a pull request and never pushes to `main`.

### Renovate's mise manager stays off (owner decision, 2026-11-28)
The hosted Renovate app cannot run `mise lock`, and its `mise` manager would only bump the explicit `bitwarden` pin, which is held back on purpose. The lock is refreshed by this workflow instead.

### The bitwarden pin is kept (owner decision, 2026-11-30)
The workflow uses `--bump`, which keeps exact versions, and never edits fragments, so `bitwarden = "2026.8.0"` stays until the owner raises it by hand after checking it against the server.

### A GitHub App token opens the pull request (owner decision, 2026-11-30)
A pull request opened or updated with `GITHUB_TOKEN` starts no `verify.yml` run, and the repository does not let `GITHUB_TOKEN` open pull requests. The writing job therefore mints a short-lived token per run with `actions/create-github-app-token` from a private GitHub App installed only on this repository, with contents and pull-requests write. Its ID and private key are repository secrets, available only to that job. Pull requests show the App as author and start `verify.yml` like any other.

Considered and not chosen: a fine-grained personal access token (long-lived, needs renewal, authored by the owner's account); `GITHUB_TOKEN` with the repository setting turned on and CI started by closing and reopening the PR; `GITHUB_TOKEN` plus a `workflow_dispatch` of `verify.yml` (runs attach to the commit, not as the PR's checks).

### verify.yml installs the locked tools (owner decision, 2026-11-30)
A new `verify.yml` job runs `mise install` for every group fragment from the lock on `ubuntu-latest` and `ubuntu-24.04-arm` when `mise.lock`, `locks/` or a fragment changes. It covers the bot pull requests and hand-made lock commits alike. Today no CI job installs tools (`MACHINE_SKIP_TOOLS=1`), so a release that fails to install or a wrong checksum would pass CI.

Considered and not chosen: installing inside the lock workflow (covers only bot PRs); no install check.

### Stale lock entries and sidecars are removed (owner decision, 2026-11-30)
After the bump, the workflow removes lock entries and `locks/` directories that the current config no longer references, so the lock stays as minimal as the owner's hand cleanup in `2026-10-30-pin-gext-python` left it. The first pull request also drops entries that are already stale. Not chosen: leaving them, which lets the lock grow with every bump.

### New releases wait 3 days (owner decision, 2026-11-30)
The workflow passes `--minimum-release-age 3d`, so a release withdrawn within its first days is never proposed. Not chosen: no delay, or 7 days.

### Weekly schedule (owner decision, 2026-12-03)
The workflow runs every Monday at 05:00 UTC, so at most one pull request per week. Not chosen: daily, monthly.

### The owner merges by hand (owner decision, 2026-12-03)
The workflow does not enable auto-merge; the owner merges each pull request. Not chosen: auto-merge (squash) after the checks pass, which would first need required checks on `main`.

### CI reads the mise version from bootstrap (owner decision, 2026-12-03)
Both workflows read `MISE_VERSION` from `bootstrap`, so there is one pin and CI locks with the version a fresh host installs. Not chosen: a separate pin in the workflow.

## Assumptions

Proposed shape, to be confirmed by the owner's review of this design:

- **Triggers:** `schedule` (Monday 05:00 UTC, `cron: '0 5 * * 1'`) and `workflow_dispatch`, no inputs. No `push`, `pull_request`, `pull_request_target` or `workflow_run`, so no outside contributor can start it or pass it data.
- **Permissions:** top-level `permissions: {}`; each job grants only what it needs. `concurrency: mise-lock` with `cancel-in-progress: false`.
- **Job `lock`** (`ubuntu-latest`, `contents: read`):
  1. `actions/checkout` with `persist-credentials: false`.
  2. Install mise at the version read from `bootstrap`, from the GitHub release archive with its published SHA-256 checked, or through `jdx/mise-action` pinned by SHA with `install: false`.
  3. Assemble a scratch `MISE_CONFIG_DIR`: `config.toml` from `home/core/.config/mise/`, `conf.d/` with a link to every `home/*/.config/mise/conf.d/*.toml`, and `mise.lock` and `locks/` linked into the checkout. Scratch `MISE_DATA_DIR`, `MISE_CACHE_DIR`, `MISE_STATE_DIR`. `MISE_GITHUB_TOKEN` is the job's read-only token, to avoid GitHub API rate limits.
  4. Run `mise lock --global --bump --minimum-release-age 3d --platform linux-x64,linux-arm64 --json` and keep the JSON as the change list.
  5. Stale entries (task 1.3): mise itself replaces bumped entries and deletes unreferenced sidecar directories (Context, task 1.2), so there is no removal script. The job runs `mise install uv` and then `mise lock --global --platform linux-x64,linux-arm64` again, so the pipx dependency graph is computed with the bumped uv, and fails if mise warns that a dependency graph was skipped. A third run must print `[]` and leave `mise.lock` and `locks/` unchanged, and every directory under `locks/` must be listed by `mise lock --global --sidecars`; otherwise the job fails. The set of `[[tools.…]]` names in the lock must equal the one before the run, since the workflow never changes fragments (guards against the pruning in Context, "Scratch config").
  6. Run `python3 -m machine_cli.mise_check`.
  7. If `git status --porcelain` shows changes only under `home/core/.config/mise/mise.lock` and `locks/`, upload them and the change list as an artifact; any other changed path fails the job.
- **verify.yml job `mise-tools`** (matrix `ubuntu-latest`, `ubuntu-24.04-arm`; `contents: read`): runs when the `changes` filter sees `home/*/.config/mise/**`, `scripts/mise-ci-config` or `bootstrap` (the mise version); installs mise as in the `lock` job, assembles the same scratch config and runs `mise install`, then checks that each tool resolves (`mise ls --current` without missing entries).
- **Job `pull-request`** (needs `lock`, runs only when it produced changes; `contents: read` for the job token): mint the App token with `actions/create-github-app-token`, checkout with `persist-credentials: false`, download the artifact, copy the files in place, build the PR body from the JSON in a script (tool names and versions come from upstream registries, so they are passed through files and environment variables, never through `${{ }}` in `run:`), then `peter-evans/create-pull-request` pinned by full SHA with the App token, a fixed branch `mise-lock-update`, a fixed title, `delete-branch: true`, and the body from the file. This job runs no mise and no repository code.
- **Commit message:** `mise: update locked tool versions`, without trailers (AGENTS.md).
- **Action pins:** every `uses:` by 40-character SHA with the version as a comment; Renovate keeps them current.

## Risks / Trade-offs

- [A compromised upstream release lands in the lock] → The lock pins checksums, the PR is reviewed before merge, and new releases wait 3 days. After merge, hosts install it within about 6 hours.
- [`mise lock` resolves npm or pypi packages and may run their code] → It runs in the read-only `lock` job with no secrets; the writing job never runs mise.
- [A bumped tool fails to install on a host] → The `mise-tools` job installs every tool on amd64 and arm64 before merge. armhf hosts are not covered by the lock today. The background update reverts a failed tool install, and the owner can revert the merge.
- [The pinned mise in CI differs from the hosts' mise and writes a lock format they cannot read] → mise keeps an existing lockfile at its format version unless `--upgrade` is passed; the workflow never passes it.
- [A remote registry is unreachable] → `--bump` fails instead of keeping old versions; the run fails, nothing is pushed, the next run retries.
- [The first run bumps many tools at once, since the lock was last refreshed by hand] → One larger PR; the owner can split it by reverting single tools in the PR branch.
- [The App's private key leaks] → It is available only to the `pull-request` job, which runs no mise and no repository code; the App can reach only this repository; the key can be rotated in the App settings.
- [The App token is not available (secrets missing, App uninstalled)] → The `pull-request` job fails; the lock job's artifact stays for inspection and nothing is pushed.

## Migration Plan

1. Merge the change.
2. Owner: create a private GitHub App (no webhook) with repository permissions Contents: read and write, Pull requests: read and write, Metadata: read; install it only on `ditschi/dotfiles`; store its client ID as the variable `MISE_LOCK_APP_ID` and its private key as the secret `MISE_LOCK_APP_PRIVATE_KEY`.
3. Start the workflow once with `workflow_dispatch` and review the first PR.

Rollback: delete the workflow file, close its open pull request and uninstall the App; the lock stays as last merged.
