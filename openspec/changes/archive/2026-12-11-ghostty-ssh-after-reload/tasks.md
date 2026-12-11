# Tasks

## 1. Implementation

- [x] 1.1 Add a test in `tests/unit/test_zsh_loader.py` that a zsh with `TERM=xterm-ghostty` and inherited `GHOSTTY_RESOURCES_DIR` defines `ssh` as a function, and with `TERM=tmux-256color` does not; verify it fails before 1.2
- [x] 1.2 Source Ghostty's zsh integration in `home/core/.shell/zsh/tools.zsh` under the TERM guard; verify with `pytest tests/unit/test_zsh_loader.py -q`
- [x] 1.3 Set `shell-integration-features = no-cursor,sudo,title,ssh-env` in `home/niri/.config/ghostty/dotfiles.ghostty` and update `test_ghostty_settings` in `tests/unit/test_niri_desktop.py`; verify with `pytest tests/unit/test_niri_desktop.py tests/unit/test_niri_config.py -q`
- [x] 1.4 Update the Ghostty ssh text in `docs/features.md`

## 2. Verification

- [x] 2.1 On the L13, check the block against Ghostty 1.4's real integration in a pty: one `_ghostty_precmd` in a fresh shell, `ssh` is a function after `exec zsh -l`
- [x] 2.2 Owner: after the update on the L13, reload Ghostty's config, run `exec zsh -l` and `ssh root@homeassistant`; the login opens a shell
- [x] 2.3 Run `pre-commit run --files <changed paths>`, `scripts/aihealth delta --config .aihealth.toml` and `openspec validate ghostty-ssh-after-reload --strict`

## Workflow follow-up

- Archive the change with spec sync (`/opsx-archive`) after the owner check 2.2.
