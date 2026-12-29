# Proposal

## Why

The owner wants the family vault MCP server `brain` (`https://brain.home.ditscher.me/mcp`) available in OpenCode for every session, ideally on every host (owner request, 2026-12-29). OpenCode reads global configuration from `~/.config/opencode/opencode.json`; today the repository has no OpenCode configuration besides the mise fragment, so `opencode mcp list` shows no servers on the L13.

The server uses OAuth 2.1 with a per-person member secret, so no token needs to live in the repository (owner decision, 2026-12-29).

## What Changes

- The `opencode` dotfile group gains a global OpenCode configuration that registers the remote MCP server `brain` at `https://brain.home.ditscher.me/mcp` for every project and session.
- The configuration contains only the server URL and no credentials; OAuth sign-in stays interactive per host with the member secret.
- `docs/tools.md` documents the configuration and the per-host sign-in.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `user-tools`: adds the global OpenCode brain MCP server registration and its per-host OAuth sign-in.

Affected profiles: every host whose host config selects the feature `opencode` (today homeserver, contabo, the L13 and the work hosts ABTVL421, ABTVL610 and LR-C-0042H; containers may select it too). Servers and desktops without the feature are unaffected.

## Impact

- New file `home/opencode/.config/opencode/opencode.json` in the dotfile group `opencode`, linked into `~/.config/opencode/opencode.json`.
- Documentation in `docs/tools.md` and the OpenSpec change `opencode-brain-mcp`.
- No code, Ansible, mise lock or feature-table changes; no secret is added.
- Where: the worktree `$(machine repo)/.worktrees/opencode-brain-mcp`, because the file is linked into `$HOME` and changes the host's OpenCode configuration.
