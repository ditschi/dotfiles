# Design

## Context

See proposal.md - Why.

Current state (checked on the L13 on 2026-12-05):

- Hosts: only `machine/hosts/ditschi-ThinkPad-L13-Yoga-Gen-2.yml` selects `niri`; it also selects `touch-device` and `stylus-touch-guard`. The CI host `tests/hosts/ci-home-laptop.yml` selects `touch-device` without `niri`. No other host has a touchscreen feature, and nothing differs from the clean setup that would need cleaning up.
- The feature `touch-device` (optional on desktops, excluded on servers and in containers) selects only the dotfile group `gnome-extensions`; `machine` installs the GNOME extensions TouchUp and Screen Rotate at the user level (archived change `touch-device-user-level`). It has no Ansible play and no packages.
- The touchscreen is the Wacom "Pen and multitouch sensor Finger" device (`/dev/input/event7`, stable link `/dev/input/by-id/usb-Wacom_Co._Ltd._Pen_and_multitouch_sensor-event-if00`, udev `ID_INPUT_TOUCHSCREEN=1`). It is `root:input 0660`; the user is not in the group `input`.
- The owner's manual test: `lisgd` 0.3.7 (Ubuntu package `lisgd`) with that device and the five gestures of the proposal. With only read access libinput failed ("Couldn't bind event from dev filesystem"); with a read+write ACL for the user it worked.
- niri 26.04 with DMS. `niri msg outputs` reports eDP-1 with `Transform: normal`. `iio-sensor-proxy` runs and `monitor-sensor --accel` reports the orientation (`normal`, `left-up`, `right-up`, `bottom-up`). Nothing in the niri session reads it; DMS has no rotation feature, and `iio-niri` or `rot8` are not packaged.
- The "ThinkPad Extra Buttons" device reports `SW_TABLET_MODE`. niri supports `switch-events { tablet-mode-on { spawn … } tablet-mode-off { spawn … } }` (only `spawn`).
- niri's `input { touch { map-to-output "…" } }` and `tablet { map-to-output "…" }` map touch and pen to one output; `calibration-matrix` works for touch since 25.11.
- `stylus-touch-guard` (system service) grabs the touchscreen exclusively while the pen is near, so no other reader, including `lisgd`, gets touch events then.
- DMS is enabled for the niri session only with a `niri.service.wants/dms.service` link that `machine` creates (`machine_cli/niri_config.py`); the requirement "DMS starts only with niri" keeps it out of GNOME and COSMIC.
- The niri entry file `home/niri/.config/niri/dotfiles.kdl` includes one file per topic from `dotfiles/`; niri supports `include optional=true`.

## Goals / Non-Goals

**Goals:**

- Gestures and rotation exist only in the niri session on hosts with `touch-device`; everywhere else nothing runs.
- Device access is limited to touchscreen devices and to the user of the active seat.

**Non-Goals:**

- Rotation or gestures in GNOME or COSMIC (GNOME has its own via the extensions).
- Rotating external monitors; only the built-in panel rotates.
- A rotation lock (owner decision Q2, 2026-12-05).
- An on-screen keyboard in tablet mode.
- Configurable gestures per host.

## Decisions

1. **The feature `touch-device` carries the change** (owner decision Q1, 2026-12-05). It additionally selects the new dotfile group `niri-touch` and gets `lisgd` and the udev rule. On a touch host without niri, everything is inert because the units start only with `niri.service` and the niri file is never read. Rejected: a new feature `niri-touch` (an extra selection per host that can be chosen without niri or a touchscreen) and an AND condition in the feature selection (new logic and a `feature-selection` spec change for one host).
2. **Rotate only in tablet mode** (owner decision Q2, 2026-12-05). A topic file `~/.config/niri/dotfiles/touch.kdl` from the group `niri-touch` binds `tablet-mode-on` to starting and `tablet-mode-off` to stopping the rotation user service; the entry file includes it with `include optional=true`, so hosts without the group read nothing. On stop the service sets the panel back to `normal`. Rejected: rotating always with a lock key, and tablet mode plus a lock key.
3. **`lisgd` from the Ubuntu package**, run by a user service `niri-touch-gestures.service` that `machine` adds to `niri.service.wants`, in the same way and in the same step as DMS. The service finds the touchscreen through udev (`ID_INPUT_TOUCHSCREEN=1`) instead of a hard-coded Wacom path and does nothing (exits cleanly, no restart loop) when there is none. Rejected: a niri `spawn-at-startup` (no restart on failure, no logs in the journal) and `touchegg`/`fusuma` (X11 or touchpad gestures only).
4. **Device access through a udev rule with `TAG+="uaccess"`** for devices with `ID_INPUT_TOUCHSCREEN=1`, installed by a new local role. logind then gives the user of the active seat read+write access, and the access ends with the session. Rejected: the group `input` (every program of the user could read every input device, including the keyboard) and a fixed ACL for one user name.
5. **One rotation script, `niri-touch-rotate`**, in the group `niri-touch` (`~/.local/bin`), run by `niri-touch-rotate.service`. It reads the orientation from `monitor-sensor --accel`, sets `niri msg output <panel> transform <t>` for the built-in panel (the output whose name starts with `eDP`, from `niri msg --json outputs`), writes the matching `lisgd -o` value to `$XDG_RUNTIME_DIR` and restarts the gesture service, which reads that value at start. Python with the standard library, like `stylus_touch_guard.py`, so the mapping is unit-tested. Rejected: a D-Bus client for `net.hadess.SensorProxy` (more code than reading `monitor-sensor`) and restarting `lisgd` from inside the script without a unit.
6. **Touch and pen follow the rotation through niri** (checked on the L13 on 2026-12-06, task 1.1): with `transform 90` niri already maps touch correctly without any setting, but the pen lands in the wrong place; with `tablet { map-to-output "eDP-1" }` the pen is correct too. `touch.kdl` therefore maps the tablet (pen) to the built-in panel; touch needs no mapping and no `calibration-matrix`.

## Proposed design

- Orientation mapping (task 1.2, 2026-12-06): with the hinge on the left the sensor reports `left-up`, and `transform 90` shows the picture upright; in that position a swipe to the user's left arrives at `lisgd` as `UD` and a swipe up as `RL`, and `lisgd -o 1` turns them back into `RL` and `DU`.

  | `monitor-sensor` | niri transform | `lisgd -o` | Source |
  |---|---|---|---|
  | `normal` | `normal` | `0` | tested |
  | `left-up` | `90` | `1` | measured |
  | `bottom-up` | `180` | `2` | derived by symmetry, checked in task 5.1 |
  | `right-up` | `270` | `3` | derived by symmetry, checked in task 5.1 |

- The udev rule file is `/etc/udev/rules.d/70-touchscreen-uaccess.rules` (before `73-seat-late.rules`, which applies `uaccess`), and the role is called `touch_device`.

## Risks / Trade-offs

- [Touches reach the application under the fingers as well, because `lisgd` does not grab the device] → The owner's test showed no disturbance (Q2 in the chat, 2026-12-05); accepted.
- [`uaccess` grants read+write on every touchscreen to the active user, also in GNOME and COSMIC] → Limited to touchscreens and to the active session; no keyboard access. Accepted.
- [A session started in tablet mode may not rotate until the next switch] → Task 1.3 showed that niri runs `tablet-mode-on` and `tablet-mode-off` when folding and unfolding (2026-12-06). Whether it also runs `tablet-mode-on` at login while folded was not tested: the owner skipped the login test so other sessions are not interrupted. Known gap, checked during the logout/login of task 5.1; if it does not fire, the owner decides between a start-up check and documenting the gap.
- [While `stylus-touch-guard` grabs the touchscreen, gestures do not work] → Intended: the pen is in use then.
- [The touch extensions of `touch-device` are GNOME-only, the new parts niri-only; the feature now covers both] → The feature help text names both.

## Migration Plan

1. Land the change; the next `machine update` on the L13 links the group `niri-touch`, enables the gesture service for `niri.service`, installs `lisgd` and the udev rule.
2. Manual cleanup on the L13, once: the ACL set by hand with `setfacl` during the test disappears on the next reboot or replug of the device; nothing else to undo (`lisgd` was installed by hand from the same package Ansible installs).
3. Log out of niri and back in so the gesture service and the `touch.kdl` include take effect.
4. Rollback: revert the branch; the next update unlinks the group and removes the wants link. `lisgd` and the udev rule stay installed (as for other removed features) and are harmless without the units.

## Open Questions

None. Q1 and Q2 were answered by the owner on 2026-12-05 (Decisions 1 and 2).
