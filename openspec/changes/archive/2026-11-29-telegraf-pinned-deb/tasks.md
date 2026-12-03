# Tasks

## 1. Tests first

- [x] 1.1 Before changing anything, record the baseline: `pytest tests/unit/test_monitoring_role.py -q` passes, and `scripts/aihealth delta --config .aihealth.toml` / `--config .aihealth-tests.toml tests` are clean.
- [x] 1.2 In `tests/unit/test_monitoring_role.py`, add tests for the new defaults:
  - The pin `monitoring_telegraf_version` is a plain `X.Y.Z` and carries the Renovate annotation comment.
  - The URL template yields `https://dl.influxdata.com/telegraf/releases/telegraf_<version>-1_<arch>.deb` and `.asc`.
  - The role no longer references `influxdata.sources`, `/etc/apt/sources.list.d` or `update_cache`.
  - Keep `test_pinned_key_has_the_influxdata_fingerprint`.
  - Verify: the new tests fail before task 2.
- [x] 1.3 In `tests/unit/test_monitoring_role.py`, add a test that `gpgv`, with the keyring the role builds from `files/influxdata-archive.asc`, rejects a tampered file and accepts a file signed by a throwaway key added to a test keyring. Do not download from InfluxData in unit tests. Verify: the test fails before task 2.

## 2. Role

- [x] 2.1 `ansible/roles/monitoring/defaults/main.yml`:
  - Replace `monitoring_repo_url` and `monitoring_source` with `monitoring_telegraf_version` (currently `1.40.4`) plus `# renovate: datasource=github-releases depName=influxdata/telegraf extractVersion=^v(?<version>.+)$`, and add the download URL base.
  - Keep `monitoring_keyring` only if the verification uses it; otherwise remove it.
  - Verify: tests 1.2 pass.
- [x] 2.2 `ansible/roles/monitoring/tasks/main.yml`: replace the source, refresh and `apt: telegraf` tasks with this sequence:
  - Read the installed version with `dpkg-query` and the architecture with `dpkg --print-architecture`; fail on an architecture other than amd64, arm64 or armhf.
  - Only when the installed version differs from `<version>-1`: `get_url` the `.deb` and `.deb.asc` into a temporary directory, verify with `gpgv` (dearmor the pinned key if `gpgv` refuses the armored file), install with `apt: deb:`, and remove the temporary directory.
  - Delete `templates/influxdata.sources.j2`.
  - Task names name Telegraf, so a failure names the install.
  - Verify: `pytest tests/unit/test_monitoring_role.py -q` passes, and `ansible-lint ansible/*.yml` is clean.
- [x] 2.3 Check by hand on this laptop, with the old source still present: the new verification step accepts the real `telegraf_1.40.4-1_amd64.deb` (download to the scratchpad and run the same `gpgv` command the role runs). Record the command and result in the PR description.

## 3. Integration tests and CI

- [x] 3.1 `tests/integration/test_host_yaml_install.py`, `assert_telegraf_installed_without_output`:
  - Keep `telegraf` is installed.
  - Replace the `influxdata.sources` exists check with: the file is absent, and the installed version equals `<pin>-1`, read from the role defaults.
  - Update the docstring.
  - Update the HTTPS comment in `tests/integration/conftest.py` that names InfluxData.
  - Verify: `pytest tests/integration -q -n 2 -m apt` and `pytest tests/integration -q -m apt_gnome` pass locally (Docker), including `assert_second_apply_is_idempotent`.
- [x] 3.2 Add `renovate.json`:
  - Extend `config:recommended`.
  - Add a regex `customManagers` entry for `ansible/roles/monitoring/defaults/main.yml` that reads the annotation from 2.1.
  - Set `"mise": {"enabled": false}`.
  - Verify: `npx --yes --package renovate -- renovate-config-validator renovate.json` reports the config valid.

## 4. Docs

- [x] 4.1 Update `ansible/roles/monitoring/README.md`:
  - Install bullet: pinned release package, signature check, Renovate bumps, no apt source.
  - The manual cleanup command from the design's Migration Plan.
- [x] 4.2 Update `docs/features.md` (Telegraf "installed from the InfluxData apt source") and the Telegraf row in `docs/architecture.md`. Verify: `git grep -n 'InfluxData apt source\|influxdata.sources' -- ':!openspec/changes/archive'` lists only this change's artifacts.

## 5. Validation

- [x] 5.1 Run `pytest tests/unit/test_monitoring_role.py tests/unit -q -k "monitoring or package"` for the role and its known consumers, then `pytest tests/unit -q`. The change touches a shared role's install path and the test helpers, so the full unit suite is warranted.
- [x] 5.2 Run `ansible-lint ansible/*.yml` and `ansible-playbook --syntax-check -i ansible/inventory/local.yml ansible/workstation.yml`.
- [x] 5.3 Run `pre-commit run --files <all changed and added paths>`, including `renovate.json` and the change directory.
- [x] 5.4 Run `scripts/aihealth delta --config .aihealth.toml` and `scripts/aihealth delta --config .aihealth-tests.toml tests`: no changed file gets worse.
- [x] 5.5 Run `openspec validate telegraf-pinned-deb --strict`.
- [ ] 5.6 Push the branch and check that `apt-rpi-zero (24.04)`, `apt-rpi-zero (26.04)` and `apt-home-laptop` pass. Re-run them at least twice to show that the intermittent failure is gone.
- [x] 5.7 Review the branch diff against main with a fresh reviewer (`/code-review` or a review subagent), because the change touches a shared Ansible role and the integration test helpers, and fix the findings before archive.

## Workflow follow-up

- 5.6 was archived open (owner decision, 2026-11-29): the three APT jobs passed once on PR #7 (`9a9c7cf`); the APT jobs on main provide the repeated runs.

- Owner: install the Renovate GitHub App on `ditschi/dotfiles`.
- Owner: run the manual cleanup from the design's Migration Plan on `ditschi-ThinkPad-L13-Yoga-Gen-2` and `contabo`, then `machine apply`.
- Separate change: scheduled GitHub workflow that runs `mise lock` and opens a pull request.
- `/opsx:archive telegraf-pinned-deb` after merge.
