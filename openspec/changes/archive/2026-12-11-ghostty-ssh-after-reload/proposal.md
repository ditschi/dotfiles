# Proposal

## Why

`ssh root@homeassistant` from Ghostty on the L13 fails with `missing or unsuitable terminal: xterm-ghostty`, although `dotfiles.ghostty` enables Ghostty's ssh integration. The shell that ran the command had been replaced with `exec zsh -l` (`reload`, or the `machine` wrapper after `machine update`). Ghostty injects its zsh integration, including the `ssh` wrapper, only into the shell it starts, so the new zsh kept `TERM=xterm-ghostty` but ran the plain `ssh`, and the remote host got a TERM it does not know. The same happens after the bash handoff on hosts whose login shell is bash.

`ssh-terminfo` is also unreliable for hosts that lose files outside their persistent storage: Ghostty caches a successful terminfo install per host and keeps sending `xterm-ghostty` after the host lost it. The Home Assistant "Advanced SSH & Web Terminal" app has `tic`, would install into `/root/.terminfo` in the app container, and loses it on every app update; a rebuilt container or reinstalled VM behaves the same. The owner chose a TERM every host knows over the extra capabilities of `xterm-ghostty` (owner decision, 2026-12-11).

## What Changes

- zsh sources Ghostty's zsh integration again when `TERM` is `xterm-ghostty` and `GHOSTTY_RESOURCES_DIR` points at it, so a shell replaced with `exec zsh` gets the `ssh` wrapper back. The integration skips itself when it is already active.
- `dotfiles.ghostty` sets `shell-integration-features = no-cursor,sudo,title,ssh-env` (without `ssh-terminfo`): remote sessions always get `TERM=xterm-256color`, plus `COLORTERM`, `TERM_PROGRAM` and `TERM_PROGRAM_VERSION` where the server accepts them.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `niri-desktop`: "Ghostty over ssh" now requires `TERM=xterm-256color` on the remote host instead of installing Ghostty's terminfo, also in a zsh that replaced the shell Ghostty started.

## Impact

- Code: `home/core/.shell/zsh/tools.zsh`, `home/niri/.config/ghostty/dotfiles.ghostty`.
- Tests: `tests/unit/test_zsh_loader.py`, `tests/unit/test_niri_desktop.py`.
- Docs: `docs/features.md`.
- Profiles: hosts with the feature `niri` (today the L13) for the Ghostty setting; the zsh part is in the `core` group but acts only in a Ghostty terminal, so other hosts and terminals are unaffected. Remote hosts reached over ssh get `xterm-256color` instead of `xterm-ghostty`.

## Where the change is made

In the Claude Code worktree `.claude/worktrees/loving-volhard-f8c463` (not the live checkout), because the change edits the zsh startup that the host's shell reads; AGENTS.md says to stay in a checkout that is not live.
