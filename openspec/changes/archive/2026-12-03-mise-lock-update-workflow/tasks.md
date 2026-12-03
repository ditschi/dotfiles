# Tasks

All local mise runs use an isolated `HOME`, `MISE_CONFIG_DIR`, `MISE_DATA_DIR`, `MISE_CACHE_DIR` and `MISE_STATE_DIR` in the scratchpad, never the host's `~/.config/mise` (its `mise.lock` links into the live checkout). This change commits no lock update; the first workflow pull request brings it.

## 1. Spike: reproduce the lock outside a host

- [x] 1.1 With mise at the `bootstrap` version (`MISE_VERSION` in `bootstrap`, 2026.10.17) in an isolated setup, assemble a config dir from `home/core/.config/mise/config.toml`, links to every `home/*/.config/mise/conf.d/*.toml`, and `mise.lock` and `locks/` copied from this checkout. Run `mise lock --global --platform linux-x64,linux-arm64` without `--bump`. Verify: the copy of `mise.lock` is byte-identical to the committed one (`cmp`), or record each difference and its cause in design.md Context.
- [x] 1.2 In the same setup, run `mise lock --global --bump --minimum-release-age 3d --platform linux-x64,linux-arm64 --json`. Verify and record in design.md Context: `bitwarden` stays 2026.8.0; the `pipx:gnome-extensions-cli` `uv.lock` still has no `resolution-markers` for Python other than 3.14; whether mise keeps the old `[[tools.…]]` entry and sidecar directory beside a bumped one; what `mise lock --global --sidecars` lists against `ls locks/*/`.
- [x] 1.3 Choose the stale-entry removal from the 1.2 result and record it in design.md Assumptions: regenerating from an empty `mise.lock` and `locks/` when that reproduces every unchanged tool byte-identically (check with `git diff` against a run of 1.1), otherwise a small script that drops unreferenced `[[tools.…]]` entries and `locks/` directories. Verify a second `mise lock --global --platform linux-x64,linux-arm64` after the removal changes nothing.

## 2. Shared config assembly

- [x] 2.1 Add `scripts/mise-ci-config` (bash, shellcheck/shfmt clean) that creates the scratch config dir of 1.1 from a checkout and prints the `MISE_*` exports; reads `MISE_VERSION` from `bootstrap` for the callers. If 1.3 chose a pruning script, add it here with unit tests in `tests/unit/` for a lock with a stale entry, an unreferenced sidecar, and nothing stale. Verify: running the script in the scratchpad and then 1.1's `mise lock` reproduces the committed lock; `pytest tests/unit/<new test> -q` passes when a pruning script was added.

## 3. Lock workflow

- [x] 3.1 Add `.github/workflows/mise-lock.yml` per design.md Assumptions: `schedule` (Monday 05:00 UTC) and `workflow_dispatch`; top-level `permissions: {}`; `concurrency`; job `lock` (`contents: read`, `persist-credentials: false`, mise install from the pinned version with checksum check, `scripts/mise-ci-config`, `mise lock --global --bump --minimum-release-age 3d --platform linux-x64,linux-arm64 --json`, stale removal of 1.3, idempotence re-run, `python3 -m machine_cli.mise_check`, fail on changed paths outside `mise.lock`/`locks/`, artifact upload); job `pull-request` (App token from `actions/create-github-app-token` with `vars.MISE_LOCK_APP_ID` and `secrets.MISE_LOCK_APP_PRIVATE_KEY`, body built from the JSON through a file, `peter-evans/create-pull-request` with branch `mise-lock-update`, commit message `mise: update locked tool versions`, no trailers). Every `uses:` pinned by 40-character SHA with a version comment. Verify: `uvx zizmor .github/workflows/mise-lock.yml` and `uvx --from actionlint-py actionlint .github/workflows/mise-lock.yml` report no finding; a review with the github-actions-hardening skill finds nothing above INFO; no `${{ }}` with registry data appears in a `run:` block.

## 4. Install check in verify.yml

- [x] 4.1 Add the job `mise-tools` to `.github/workflows/verify.yml`: a `mise` output in the `changes` filter for `home/*/.config/mise/**`; matrix `ubuntu-latest` and `ubuntu-24.04-arm`; job `permissions: contents: read`; mise at the `bootstrap` version, `scripts/mise-ci-config`, `mise install`, and a check that `mise ls --current --json` lists every tool as installed. Leave the other jobs unchanged. Verify: `uvx --from actionlint-py actionlint .github/workflows/verify.yml` passes, and the commands of the job run locally in the scratchpad setup on x64 and install every tool.
  Result (2026-12-03): actionlint passes; the job's `run:` steps ran locally with mise 2026.10.17 on x64 and installed all 26 configured tools ("26 tools checked"); the 27th lock entry, `python`, is the interpreter locked for `pipx:gnome-extensions-cli`.
- [x] 4.2 Update `docs/testing.md` (CI list: the `mise-tools` job) and `docs/tools.md` (the weekly workflow, the 3-day release age, the held `bitwarden` pin, and that a hand-made `mise lock` stays possible). Verify both statements match the workflow files.
  Result: `docs/tools.md` matches `mise-lock.yml` (cron `0 5 * * 1`, `--bump --minimum-release-age 3d`, branch and title, bitwarden pin kept by the fragment); `docs/testing.md` matches the `mise` filter of `verify.yml`.

## 5. Validation

- [x] 5.1 Targeted checks: 2.1's unit test if present, `python3 -m machine_cli.mise_check`, zizmor and actionlint on both workflows. Record commands and results here. The change adds no Python to `machine_cli` and does not touch shared test configuration, so no full unit suite is needed unless a pruning script was added that `machine_cli` imports.
  Result: no unit test was added (no script in `machine_cli`). `uv run --no-project --with 'PyYAML>=6.0' python3 -m machine_cli.mise_check`: rc 0. `actionlint` (shellcheck from `shellcheck-py`) on both workflows: no findings. `zizmor --offline`: `mise-lock.yml` no findings (pedantic: 3 informational); `verify.yml` 45 findings, the same count as on main, all in the existing jobs, none in `mise-tools`.
- [x] 5.2 `scripts/aihealth delta --config .aihealth.toml` (and `--config .aihealth-tests.toml tests` if a test was added): no file gets worse.
  Result: `scripts/mise-ci-config` new file, score 10.00; no other file in scope (YAML and Markdown are not scanned). No test was added.
- [x] 5.3 `pre-commit run --files <changed paths>` including untracked files.
  Result: all hooks pass on both workflows, `scripts/mise-ci-config`, both docs and the change files, after an `SC2016` directive with reason in `scripts/mise-ci-config` (the literal `${MISE_VERSION:-…}` line of `bootstrap` is matched).
- [x] 5.4 `openspec validate mise-lock-update-workflow --strict`.
  Result: `Change 'mise-lock-update-workflow' is valid`.
- [x] 5.5 Review the branch diff against main with a fresh reviewer (`/review` or a review subagent), since the change touches the CI config, and fix findings before archive.
  Result: a review subagent found no blocking issue. Fixed: `bootstrap` added to the `mise` filter (docs/testing.md, design.md); PR-body cells collapsed to one line in a code span; the `mise_check` step moved before the lock step so a lock write by `mise exec` cannot pass the stability check. Not changed: artifact re-check in the `pull-request` job (the lock job already limits paths; `add-paths` limits the commit). Left for the first run: `mise-tools` on arm64 and that sidecar deletions reach the signed commit. The lock job ran locally again after the fixes (`changed=true`, bitwarden 2026.8.0 kept); actionlint and zizmor still clean.

## Workflow follow-up

- Owner: create and install the GitHub App and store `MISE_LOCK_APP_ID` and `MISE_LOCK_APP_PRIVATE_KEY` (design.md Migration Plan, step 2).
- After merge: start `mise-lock.yml` once with `workflow_dispatch`; check that its pull request runs the `verify.yml` jobs, including `mise-tools` on both architectures.
- Archive the change.
