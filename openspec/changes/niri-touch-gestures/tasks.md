# Tasks

## 1. Hardware checks on the L13 (with the owner, before code)

- [x] 1.1 Check that niri maps touch and pen with the output transform: add `input { touch { map-to-output "eDP-1" } tablet { map-to-output "eDP-1" } }` temporarily, run `niri msg output eDP-1 transform 90`, tap a button and draw with the pen, then `transform normal`; record in design.md Decision 6 whether a `calibration-matrix` is needed
- [x] 1.2 Fix the orientation mapping: for each `monitor-sensor --accel` orientation (`left-up`, `right-up`, `bottom-up`) find the niri transform that shows the picture upright and the `lisgd -o` value that keeps a three-finger swipe to the user's left on "focus column right"; replace the "Proposed design" mapping in design.md with the measured table
- [x] 1.3 Check whether niri runs `tablet-mode-on` when a session starts in tablet mode (temporary `switch-events` with `spawn "notify-send" "tablet on"`, log in while folded); record the result in design.md Risks and, if it does not fire, decide with the owner between a start-up check and documenting the gap. Result: the switch events fire when folding; the login part was skipped by the owner (no interrupting other sessions) and moves to 5.1

## 2. Provisioning (feature `touch-device`)

- [x] 2.1 Add `lisgd` under `touch-device` in `ansible/group_vars/all/packages.yml`; verify with the package-resolution unit tests (`pytest tests/unit -q -k packages`)
- [ ] 2.2 Add the local role `touch_device` with the udev rule `/etc/udev/rules.d/70-touchscreen-uaccess.rules` (`ENV{ID_INPUT_TOUCHSCREEN}=="1"`, `TAG+="uaccess"`), a handler that reloads and triggers udev for the input subsystem, a role README, and its play in `ansible/workstation.yml` gated by `'touch-device' in machine_features`; verify with `ansible-lint ansible/*.yml` and, on the L13, `getfacl` on the touchscreen showing `user:ditschi:rw-` after a fresh login without the manual ACL
- [x] 2.3 Update the `touch-device` help text in `ansible/group_vars/all/features.yml` to name the GNOME extensions and the niri gestures/rotation, and add `niri-touch` to its `groups`; verify with `pytest tests/unit/test_features.py -q` (add a case: `touch-device` selects `gnome-extensions` and `niri-touch`)
- [x] 2.4 Update `ansible/README.md` (role table) and the local-roles list wherever docs repeat it; verify by `grep -rn stylus_touch_guard docs ansible/README.md Readme.md` showing `touch_device` next to it

## 3. Dotfile group `niri-touch`

- [x] 3.1 Add `[dotfile_groups.niri-touch]` (`root = "home/niri-touch"`) to `mise.toml`; verify with the dotfile-group unit tests (`pytest tests/unit -q -k dotfile`)
- [x] 3.2 Write `home/niri-touch/.local/bin/niri-touch-rotate` (Python, stdlib): read `monitor-sensor --accel`, find the `eDP*` output from `niri msg --json outputs`, set its transform, write the `lisgd -o` value to `$XDG_RUNTIME_DIR/niri-touch-orientation`, restart `niri-touch-gestures.service`; on SIGTERM set `normal` and `0` and restart the gestures once; add `tests/unit/test_niri_touch_rotate.py` for the mapping, output selection and the stop path; verify with that test file
- [x] 3.3 Write the user units `niri-touch-gestures.service` (finds the device by `ID_INPUT_TOUCHSCREEN=1` via `udevadm`, reads the orientation file, defaults to `0`, runs `lisgd` with the five gestures of the spec, exits 0 without a device, `Restart=on-failure`, `BindsTo=niri.service`, so a late try-restart cannot start it without niri; a small script `niri-touch-gestures` in the same group does the udev lookup and is unit-tested) and `niri-touch-rotate.service` (`BindsTo=niri.service`, no `[Install]` target) under `home/niri-touch/.config/systemd/user/`; verify with `systemd-analyze --user verify` on both files
- [x] 3.4 Add `home/niri-touch/.config/niri/dotfiles/touch.kdl` with `tablet { map-to-output }` for the pen (touch needs none, per 1.1) and `switch-events` starting/stopping `niri-touch-rotate.service`; add `include optional=true "dotfiles/touch.kdl"` to `home/niri/.config/niri/dotfiles.kdl`; verify with `niri validate` on the L13 config, and on a host without the group that `niri validate` still passes

## 4. Enabling for the niri session

- [x] 4.1 In `machine_cli/niri_config.py`, next to the DMS handling, add `niri-touch-gestures.service` to `niri.service.wants` when the unit file is linked, and remove that wants link when it is not; add cases to `tests/unit/test_niri_config.py` (unit present → link created once; unit absent with stale link → link removed; host without niri → nothing); verify with `pytest tests/unit/test_niri_config.py -q`
- [x] 4.2 Document the feature in `docs/features.md` (`touch-device` paragraph) and in `docs/thinkpad-l13-yoga-gen2.md` (gestures, rotation in tablet mode, `journalctl --user -u niri-touch-gestures -u niri-touch-rotate` for debugging, `lisgd` has no shell completion); verify the documented commands run on the L13

## 5. Integration on the L13

- [ ] 5.1 Run `machine update` from the worktree's branch on the L13 (via `machine testenv` first for the user-level steps), log out of niri and back in, and check every scenario of `specs/niri-touch/spec.md`: gestures, GNOME login without the services, rotation only in tablet mode, tap and swipe in portrait (all four orientations), and whether rotation starts after a login while folded (design Risks)
- [x] 5.2 Check that the CI host profile `ci-home-laptop` (touch-device without niri) still passes its tests: `pytest tests/unit/test_host_profiles.py -q`

## 6. Validation

- [x] 6.1 `pytest tests/unit -q` (cross-module: feature table, packages, dotfile groups, `machine_cli`)
- [x] 6.2 `ansible-lint ansible/*.yml`
- [x] 6.3 `pre-commit run --files <changed paths>` including the new untracked files
- [x] 6.4 `scripts/aihealth delta --config .aihealth.toml`: no changed file worse, new files without findings
- [x] 6.5 `openspec validate niri-touch-gestures --strict`
- [x] 6.6 Review the branch diff against main with a fresh reviewer (`/review` or a review subagent), because the change adds an Ansible role and play and touches two capabilities; fix findings before archive

## Workflow follow-up

- Archive the change with spec sync (`/opsx:archive`, option 1) after validation passes.
- The manual `setfacl` ACL from the test needs no cleanup; it ends with the next reboot (design Migration Plan).
