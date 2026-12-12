# Design

## Context

- Hosts: only `machine/hosts/ditschi-ThinkPad-L13-Yoga-Gen-2.yml` selects `niri`. The L13 runs Ghostty 1.4.0 from the Dux PPA with `/bin/zsh` as login shell; the effective config has `shell-integration-features = no-cursor,sudo,title,ssh-env,ssh-terminfo,path`. Its `ghostty +ssh-cache` holds Contabo and homeserver, not homeassistant.
- Ghostty 1.4's `ssh` wrapper calls `ghostty +ssh`: with `ssh-terminfo` it installs the terminfo on the first connection, caches the host and then sends `TERM=xterm-ghostty`; after a failed install, or with only `ssh-env`, it sends `TERM=xterm-256color`.
- Reproduced on the L13 in a pty with Ghostty's injected environment: a fresh zsh has `ssh` as a function; after `exec zsh -l`, `ssh` is the plain command while `TERM=xterm-ghostty` and `GHOSTTY_SHELL_FEATURES` stay set. Ghostty documents that `exec zsh` drops its automatic integration and that `.zshrc` can source `ghostty-integration` by hand.
- `exec zsh -l` runs in `reload` and in the `machine` wrapper after a successful `machine update` (`home/core/.shell/common/update-state.sh`), and the bash handoff execs zsh.
- Home Assistant OS, "Advanced SSH & Web Terminal" app: `tic` and `infocmp` exist; `/root` is in the container, only some dotfiles link to `/data`.
- `~/.ssh/config` is managed by the `core` group (spec `ssh-client-config`); a per-host `SetEnv TERM` would not help, because ssh sends TERM with the pty request.

## Decisions

- **Source Ghostty's zsh integration in `tools.zsh`** when `TERM == xterm-ghostty` and `$GHOSTTY_RESOURCES_DIR/shell-integration/zsh/ghostty-integration` is readable. Its entrypoint returns when `_ghostty_state` is set, so a shell Ghostty started is not initialized twice (checked on the L13: one `_ghostty_precmd`). The TERM guard keeps it out of tmux panes and other terminals that inherit Ghostty's variables. Alternative rejected: replacing `exec zsh -l` in `reload` and `machine`; the bash handoff and manual `exec zsh` would still lose the integration.
- **`ssh-env` without `ssh-terminfo`** (owner decision, 2026-12-11): every remote host gets `TERM=xterm-256color`. Normal VMs such as Oracle or Contabo lose only capabilities beyond `xterm-256color` (styled underlines, synchronized output); hosts that lose their terminfo no longer break the login. Alternative rejected: keep `ssh-terminfo` and remove a host from the cache with `ghostty +ssh-cache --remove=<user@host>` after each loss.
- **No bash counterpart.** Ghostty starts the login shell, which is zsh on the hosts with the feature, and the handoff ends in zsh.

## Risks / Trade-offs

- [A later Ghostty renames `shell-integration/zsh/ghostty-integration` or drops its re-entry guard] → the readable-file check skips a missing file; the unit test pins the expected behaviour of the block.
- [Remote programs that check for `xterm-ghostty` features lose them] → accepted by the owner.

## Migration Plan

On each Ghostty host after the update: reload the Ghostty config (Ctrl+Shift+,) or restart `app-com.mitchellh.ghostty.service`, and open new shells. The terminfo cache is no longer read; `ghostty +ssh-cache --clear` removes it (optional). Terminfo already installed on remote hosts stays and does no harm.
