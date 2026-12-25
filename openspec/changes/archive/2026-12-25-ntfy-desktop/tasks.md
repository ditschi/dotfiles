# Tasks

## 1. Preparatory refactoring

- [x] 1.1 In `machine_cli/updates.py`, find a feature unit and its leftover enable link in any `*.wants` directory instead of only `default.target.wants` (one helper used by `ssh_tunnel_units`, cleanup in `_apply_unit_states`), without changing what happens for the existing units; own commit; verify with `pytest tests/unit/test_work_net_units.py -q` before and after

## 2. One message becomes a notification (tracer bullet)

- [x] 2.1 Add the feature `ntfy-desktop` to `ansible/group_vars/all/features.yml` (group `ntfy-desktop`; private desktop optional; work, server, container excluded) and the dotfile group to `mise.toml`; test first in `tests/unit/test_features.py`; verify with `pytest tests/unit/test_features.py tests/unit/test_dotfiles.py -q`
- [x] 2.2 Add `home/ntfy-desktop/.local/bin/ntfy-desktop` with the mode `show <urgency>`: title or topic, escaped body, urgency, `notify-send` call; test first in `tests/unit/test_ntfy_desktop.py` through the script's functions with a fake `notify-send`; verify with `pytest tests/unit/test_ntfy_desktop.py -q`
- [x] 2.3 Add the service mode: token through the env loader, exit 78 with a hint when it is missing, replace itself with `ntfy subscribe --from-config`; tests with real env files (plain and with `export` lines) in a temporary home
- [x] 2.4 Add `home/ntfy-desktop/.config/ntfy/client.yml` (server, four topics, urgency per topic) and `home/ntfy-desktop/.config/systemd/user/ntfy-desktop.service` (graphical session, restart, no restart on 78); tests read both files
- [x] 2.5 Enable and disable the unit with the feature in `machine_cli/updates.py`; test first in `tests/unit/test_work_net_units.py` (enable, disable, leftover link in `graphical-session.target.wants`)

## 3. Client installation

- [x] 3.1 Add `home/ntfy-desktop/.config/mise/conf.d/61-ntfy-desktop.toml` with the GitHub release of `binwiederhier/ntfy` and lock it for `linux-x64` and `linux-arm64` (`scripts/mise-ci-config`, `mise lock --global --platform linux-x64,linux-arm64`); verify with `pytest tests/unit/test_mise_tools.py -q` and that the lockfile holds both platforms with checksums
- [x] 3.2 Completion: ntfy ships no Bash or Zsh completion; say so in the docs

## 4. Click link and replacement

- [x] 4.1 Link: an `http(s)` click link as a link line under the text, other schemes ignored (first built as a notification action; replaced after the rollout showed that Ubuntu's AppArmor profile of `notify-send` allows no actions)
- [x] 4.2 Replacement: remember the notification id per sequence id under `$XDG_RUNTIME_DIR/ntfy-desktop/` and show a follow-up with `--replace-id`; test first

## 5. Docs and host

- [x] 5.1 Describe the feature in `docs/features.md`: what it does, token (`NTFY_TOKEN`, where it is stored per Q1), topics and urgencies, test message, log, undo, no completion
- [x] 5.2 Fold the answers to Q1 to Q3 into `design.md`; select the feature in the host file per Q2

## 6. Validation

- [x] 6.1 `scripts/aihealth delta --config .aihealth.toml`: no finding in new files, no changed file worse
- [x] 6.2 `pytest tests/unit -q` (the change touches the update flow, which is shared infrastructure)
- [x] 6.3 `pre-commit run --files <changed paths>`, then `openspec validate ntfy-desktop --strict`
- [x] 6.4 Review the branch diff against main with a fresh reviewer, because the change touches the update flow in `machine_cli`; fix findings
- [x] 6.5 On the ThinkPad L13 after the merge and with the token in place: `machine update`, `systemctl --user is-active ntfy-desktop`, publish a test message to `notice`; the owner confirms the pop-up, the link in the text and the replacement (done 2026-12-24: unit active, test messages shown, the second replaced the first; confirmed by the owner 2026-12-25)

## Workflow follow-up

- Archive the change with `/opsx:archive` after the rollout check.
