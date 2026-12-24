# Proposal

## Why

The owner's homelab pushes its alerts through a self-hosted ntfy server to the phone, and the long-term goal is to drop the alert mails. For that the push has to reach the owner everywhere, also on the laptop while no browser runs. The owner accepted the recommendation to run the ntfy command-line client as a systemd user service that hands each message to the desktop's notification service, and to set this up in the dotfiles, because machine setup lives here.

## What Changes

- New feature `ntfy-desktop` with the dotfile group `home/ntfy-desktop/`: optional on private desktops, excluded for work, on servers and in containers.
- The group installs the ntfy command-line client with `mise` (GitHub release, pinned in `mise.lock`).
- A systemd user unit `ntfy-desktop.service` runs with the graphical session and keeps the client subscribed; `machine update` enables it with the feature and disables it without.
- A client configuration subscribes to the topics `alerts`, `home`, `battery` and `notice` on `https://ntfy.ditscher.me`; each message becomes a desktop notification with an urgency per topic (`alerts` critical, `home` normal, `battery` and `notice` low).
- A click on the notification opens the message's link; a second message with the same sequence id replaces the first notification.
- The access token comes from the env files as `NTFY_TOKEN` and is never stored in the repository.
- `machine update` cleans up the enable link of a feature unit in any `*.wants` directory, not only in `default.target.wants`.
- Docs: `docs/features.md` describes the feature, the token and how to test and undo it.

## Capabilities

### New Capabilities
- `ntfy-desktop`: ntfy push messages as desktop notifications on hosts with the feature `ntfy-desktop`.

### Modified Capabilities
- None. `feature-selection`, `user-tools`, `env-files` and `update-flow` keep their requirements; the feature uses them as they are.

## Impact

- Profiles: private desktops that select `ntfy-desktop`. Work hosts, servers and containers are unaffected, the feature is excluded there.
- Code: `home/ntfy-desktop/` (new: mise fragment, `~/.config/ntfy/client.yml`, `~/.local/bin/ntfy-desktop`, `~/.config/systemd/user/ntfy-desktop.service`), `mise.toml`, `home/core/.config/mise/mise.lock`, `ansible/group_vars/all/features.yml`, `machine_cli/updates.py`, tests under `tests/unit/`, `docs/features.md`.
- New external dependency: release builds of `binwiederhier/ntfy` on GitHub, and the owner's ntfy server at run time.
- Made in the worktree `$(machine repo)/.worktrees/ntfy-desktop`, because the change adds a dotfile group and changes what `machine update` enables on a host.
