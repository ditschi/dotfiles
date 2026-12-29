# Design

## Context

See proposal.md - Why.

Current state (checked 2026-12-29):

- OpenCode V2 reads global configuration from `~/.config/opencode/opencode.json(c)`; remote MCP servers live under `mcp.servers.<name>` and the default model is the root `model` field in `provider/model` format. Remote MCP servers use OAuth by default when `oauth` is not set.
- The `opencode` dotfile group (`home/opencode`) currently contains only `.config/mise/conf.d/32-opencode.toml`; no `opencode.json` is tracked in the repository.
- Hosts selecting feature `opencode`: homeserver, contabo, the L13 (`home/opencode`), and the work hosts ABTVL421, ABTVL610 and LR-C-0042H; the feature is optional in containers. Of these, only the work hosts lack feature `claude-code`; homeserver, contabo and the L13 select both `claude-code` and `opencode`.
- On the L13, `opencode auth list` shows `Claude Agent … stored` (backed by the local Claude Code login) and `opencode models` lists `claude-agent/opus` along with the Claude Agent model catalog and other providers. The Claude Agent provider requires Claude Code 2.1.248 or newer on the same machine as the OpenCode server.
- Existing OpenCode config on reachable hosts: the L13 has `~/.config/opencode/service.json` only; contabo has an empty `~/.config/opencode/`; netmaster (no `opencode` feature) has no `~/.config/opencode/`. homeserver and privatecloud could not be reached from this session (SSH authentication failed), and the work hosts were not reachable. No existing `opencode.json` was found where checked.
- `machine` deploys group files as symlinks; if a host already has a regular `opencode.json` with different content, `clear_conflicting_targets` moves it aside to `opencode.json.pre-dotfiles` instead of merging it.
- vault-cortex at `https://brain.home.ditscher.me/mcp` advertises OAuth 2.1 with CIMD and dynamic client registration. On the home network `brain.home.ditscher.me` resolves to `192.168.1.2`; public DNS resolves to `87.123.131.180` (the public edge). The endpoint contains the family vault and requires a per-person member secret on the consent page.
- Sign-ins last 60 days from last use; changing `MEMBER_SECRETS` signs out members.

## Goals / Non-Goals

**Goals:**

- Every OpenCode project and session on a host with feature `opencode` has the `brain` remote MCP server configured and defaults to Claude Opus through Claude Agent.
- No secret is committed; MCP OAuth and Claude Code/Claude Agent sign-in happen per host.
- Existing host configurations keep working and are not silently overwritten.

**Non-Goals:**

- Registering the server in Claude Code or other clients.
- Automating OAuth or Claude subscription sign-in, or sharing credentials between hosts.
- Installing or enabling Claude Code on work hosts as part of this change; that stays a per-host feature choice.
- Restricting which hosts may sign in (work/private separation is a usage decision, see Risks).

## Decisions

1. **Put the config in the existing `opencode` dotfile group** (owner decision, 2026-12-29: ideally every host with OpenCode). The entry therefore reaches private and work hosts alike; no new feature, group or feature-table entry is needed. Rejected: a separate feature/group selected only on private hosts (more selection surface and host configs to maintain for one static config).
2. **Register the server by URL only and rely on OpenCode's OAuth flow.** No bearer token or other secret goes into the configuration. Each host signs in once through `/mcps` or `opencode mcp auth brain` and approves with the member secret from Bitwarden (`brain MCP member secret (chris)`). Rejected: header-based auth with a shared token (the server provides OAuth and member-scoped sessions; putting a secret in dotfiles would violate the repository rule).
3. **Set the default model to `claude-agent/opus`** (owner decision, 2026-12-29). OpenCode V2 serves the Claude subscription through the `claude-agent` provider, which runs the local Claude Code and uses its login (`claude auth login`). `opus` is Claude Code's alias for the current Opus model; a pinned exact model ID would go stale. The root `model` selection sets only the default provider and model (OpenCode's models documentation notes that the root selection does not retain a variant even though the schema accepts one), so this change sets no effort variant and `#high` stays a per-session or per-agent choice. Rejected: the `anthropic` provider with an API key (would bill the API instead of the subscription and require a stored secret).
4. **Keep the configuration minimal** (model, type `remote`, URL) and let OpenCode use its defaults for OAuth, timeouts and connection pooling. The server supports CIMD, so no pre-registered client ID is needed.
5. **Treat work hosts as intentionally configured but unsigned.** On hosts without a Claude Code login the configured model is unavailable and OpenCode falls back to another available supported model (preferring a recently used enabled session model, otherwise the first available chat-capable model); without MCP OAuth no vault access exists. The owner should not sign in on work hosts unless wanted (and `claude-code` is not selected there today). Rejected: hiding the entries on work hosts via a new private-only feature (see Decision 1); this is documented in `docs/tools.md` instead.
6. **Document the file and sign-ins in `docs/tools.md`**; no test is added for static JSON wiring.

## Risks / Trade-offs

- [A work host with feature `opencode` gets the entries and can sign in to the family vault or Claude subscription if the owner approves it there] → Documented; without sign-in the server stays disconnected and the model is unavailable. No technical context restriction.
- [A host with `opencode` but without `claude-code` (the work hosts today) cannot resolve `claude-agent/opus`] → OpenCode falls back to another available model; add the `claude-code` feature and sign in if the subscription should be used there.
- [An existing `~/.config/opencode/opencode.json` on a host is moved to `opencode.json.pre-dotfiles` by the dotfile apply] → Checked reachable hosts (none found). On any unchecked host, merge its settings into the dotfile config before or after the first `machine update`; the backup remains next to it.
- [MCP OAuth sign-in is manual per host and expires after 60 days without use; Claude Agent depends on the Claude Code login on each host] → Use refreshes the credentials; re-run the sign-in when needed.

## Migration Plan

1. Land the change; the next `machine update` on each host with feature `opencode` links `~/.config/opencode/opencode.json`.
2. If a host had an existing `opencode.json`, merge its settings into the dotfile file (the old file stays as `opencode.json.pre-dotfiles`) and commit the merge.
3. On each host where the vault should be available, sign in once through OpenCode `/mcps` or `opencode mcp auth brain` with the member secret; verify with `opencode mcp list`.
4. On each host where the Claude subscription should be the default, run `claude auth login` (Claude Code must be installed and logged in), connect Claude Agent with `/connect` or `opencode auth login claude-agent`, and verify that `opencode models` lists `claude-agent/opus`; new sessions then start on Opus.
5. Rollback: revert the branch; the next update unlinks the config file and OpenCode no longer offers the server or default model. Stored credentials can be removed with `opencode mcp logout brain` and the provider logout command.

## Open Questions

None. The owner requested the global configuration for all hosts, OAuth without committed secrets, and the Claude subscription with Opus as default on 2026-12-29.
