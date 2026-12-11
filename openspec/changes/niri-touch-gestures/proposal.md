# Proposal

## Why

The owner wants to switch between windows on the touchscreen of the ThinkPad L13 Yoga in the niri session with multi-finger swipes, above all a three-finger horizontal swipe between columns. niri 26.04 recognises swipe gestures only on touchpads; on a touchscreen it offers only dragging a window by its title bar or with Super. The owner tested `lisgd` by hand on 2026-12-05: all gestures below worked and did not disturb the applications under the fingers.

The niri session also does not rotate the screen today: `iio-sensor-proxy` runs, but nothing passes the orientation to niri, so the display stays in landscape in tablet mode. The owner decided to add automatic rotation in the same change, with the gestures rotating along.

Hosts without a touchscreen and the GNOME and COSMIC sessions on the same laptop must not be affected (owner requirement).

## What Changes

- In the niri session on a touch host, `lisgd` runs as a user service and maps touchscreen swipes to niri actions: three fingers left/right focus the column to the right/left, three fingers up/down switch the workspace, four fingers up toggle the overview.
- In the niri session on a touch host, the built-in display follows the accelerometer (`iio-sensor-proxy`) and niri's output transform is set to match. When the orientation changes, `lisgd` restarts with the matching orientation so the swipe directions stay the same for the user. Touch and pen input land where they are touched in every orientation.
- A udev rule gives the user of the active seat read and write access to touchscreen devices only, so `lisgd` runs without the group `input`.
- Provisioning installs `lisgd`.
- Nothing starts outside the niri session; on hosts without the feature nothing is installed, linked or enabled.

## Capabilities

### New Capabilities

- `niri-touch`: touchscreen gestures and automatic screen rotation in the niri session on touch hosts, including device access and provisioning of `lisgd`.

### Modified Capabilities

- `system-provisioning`: the list of local roles gains the role that installs the udev rule for touchscreen access.

Affected profiles: desktops (private and work) whose host config selects the feature that carries this change (`touch-device`, see design Decision 1); today only the ThinkPad L13 Yoga Gen 2 has both `touch-device` and `niri`. The CI host `ci-home-laptop` has `touch-device` without `niri`. Servers and containers are unaffected; the feature table excludes `touch-device` and `niri` there.

## Impact

- New dotfile group `niri-touch` (`mise.toml`, `ansible/group_vars/all/features.yml`): user units for gestures and rotation, the rotation script, and a niri topic file included optionally from `home/niri/.config/niri/dotfiles.kdl`.
- New local Ansible role for the udev rule, a play in `ansible/workstation.yml`, and `lisgd` in `ansible/group_vars/all/packages.yml`.
- `machine_cli`: enabling the gesture unit for `niri.service`, next to the existing DMS handling in `machine_cli/niri_config.py`.
- Tests: `tests/unit/test_features.py`, tests for the rotation script and for the unit enabling.
- Docs: `docs/features.md`, `docs/thinkpad-l13-yoga-gen2.md`, `ansible/README.md`.
- Where: the worktree `$(machine repo)/.worktrees/niri-touch-gestures`, because the change edits `machine_cli/`, `ansible/` and dotfile groups that are linked into `$HOME` and affect the host's session on the next `machine` run.
