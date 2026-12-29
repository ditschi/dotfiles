# Proposal

## Why

The owner wants the family vault MCP server `brain` (`https://brain.home.ditscher.me/mcp`) available in OpenCode for every session, ideally on every host (owner request, 2026-12-29). The owner also wants OpenCode to use the Claude subscription with Opus as the default model on every device (owner request, 2026-12-29). OpenCode reads global configuration from `~/.config/opencode/opencode.json`; today the repository has no OpenCode configuration besides the mise fragment, so `opencode mcp list` shows no servers on the L13 and the default model is not pinned.

Both integrations keep credentials out of the repository: the MCP server uses OAuth 2.1 with a per-person member secret, and Claude Agent uses the local Claude Code login (owner decision, 2026-12-29).

## What Changes

- The `opencode` dotfile group gains a global OpenCode configuration that registers the remote MCP server `brain` at `https://brain.home.ditscher.me/mcp` for every project and session.
- The same global configuration sets the default model to `claude-agent/opus`, so new OpenCode sessions use Claude Opus through the Claude subscription where Claude Agent is connected.
- The configuration contains no credentials; MCP OAuth and Claude Agent sign-in stay interactive per host.
- `docs/tools.md` documents the configuration and the per-host sign-ins.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `user-tools`: adds the global OpenCode brain MCP server registration, the Claude Agent Opus default model, and their per-host sign-ins.

Affected profiles: every host whose host config selects the feature `opencode` (today homeserver, contabo, the L13 and the work hosts ABTVL421, ABTVL610 and LR-C-0042H; containers may select it too). Servers and desktops without the feature are unaffected.

## Impact

- New file `home/opencode/.config/opencode/opencode.json` in the dotfile group `opencode`, linked into `~/.config/opencode/opencode.json`.
- Documentation in `docs/tools.md` and the OpenSpec change `opencode-global-config`.
- No code, Ansible, mise lock or feature-table changes; no secret is added.
- Where: the worktree `$(machine repo)/.worktrees/opencode-brain-mcp`, because the file is linked into `$HOME` and changes the host's OpenCode configuration.
