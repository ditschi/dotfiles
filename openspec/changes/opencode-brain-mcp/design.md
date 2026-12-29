# Design

## Context

See proposal.md - Why.

Current state (checked 2026-12-29):

- OpenCode V2 reads global configuration from `~/.config/opencode/opencode.json(c)` and remote MCP servers from `mcp.servers.<name>`. Remote servers use OAuth by default when `oauth` is not set.
- The `opencode` dotfile group (`home/opencode`) currently contains only `.config/mise/conf.d/32-opencode.toml`; no `opencode.json` is tracked in the repository.
- Hosts selecting feature `opencode`: homeserver, contabo, the L13 (`home/opencode`), and the work hosts ABTVL421, ABTVL610 and LR-C-0042H; the feature is optional in containers.
- Existing OpenCode config on reachable hosts: the L13 has `~/.config/opencode/service.json` only; contabo has an empty `~/.config/opencode/`; netmaster (no `opencode` feature) has no `~/.config/opencode/`. homeserver and privatecloud could not be reached from this session (SSH authentication failed), and the work hosts were not reachable. No existing `opencode.json` was found where checked.
- `machine` deploys group files as symlinks; if a host already has a regular `opencode.json` with different content, `clear_conflicting_targets` moves it aside to `opencode.json.pre-dotfiles` instead of merging it.
- vault-cortex at `https://brain.home.ditscher.me/mcp` advertises OAuth 2.1 with CIMD and dynamic client registration. On the home network `brain.home.ditscher.me` resolves to `192.168.1.2`; public DNS resolves to `87.123.131.180` (the public edge). The endpoint contains the family vault and requires a per-person member secret on the consent page.
- Sign-ins last 60 days from last use; changing `MEMBER_SECRETS` signs out members.

## Goals / Non-Goals

**Goals:**

- Every OpenCode project and session on a host with feature `opencode` has the `brain` remote MCP server configured.
- No secret is committed; OAuth sign-in happens per host.
- Existing host configurations keep working and are not silently overwritten.

**Non-Goals:**

- Registering the server in Claude Code or other clients.
- Automating OAuth sign-in or sharing OAuth credentials between hosts.
- Restricting which hosts may sign in (work/private separation is a usage decision, see Risks).

## Decisions

1. **Put the config in the existing `opencode` dotfile group** (owner decision, 2026-12-29: ideally every host with OpenCode). The entry therefore reaches private and work hosts alike; no new feature, group or feature-table entry is needed. Rejected: a separate feature/group selected only on private hosts (more selection surface and host configs to maintain for one static URL).
2. **Register the server by URL only and rely on OpenCode's OAuth flow.** No bearer token or other secret goes into the configuration. Each host signs in once through `/mcps` or `opencode mcp auth brain` and approves with the member secret from Bitwarden (`brain MCP member secret (chris)`). Rejected: header-based auth with a shared token (the server provides OAuth and member-scoped sessions; putting a secret in dotfiles would violate the repository rule).
3. **Keep the configuration minimal** (type `remote`, URL) and let OpenCode use its defaults for OAuth, timeouts and connection pooling. The server supports CIMD, so no pre-registered client ID is needed.
4. **Treat work hosts as intentionally configured but unsigned.** The URL is not a secret and can be reached through public DNS, but without an interactive sign-in on that host no OAuth credentials exist and OpenCode cannot access the vault. The owner should not sign in on work hosts unless that is wanted. Rejected: hiding the entry on work hosts via a new private-only feature (see Decision 1); this is documented in `docs/tools.md` instead.
5. **Document the file and sign-in in `docs/tools.md`**; no test is added for static JSON wiring.

## Risks / Trade-offs

- [A work host with feature `opencode` gets the entry and can sign in to the family vault if the owner approves it there] → Documented; without sign-in the server stays disconnected. No technical context restriction.
- [An existing `~/.config/opencode/opencode.json` on a host is moved to `opencode.json.pre-dotfiles` by the dotfile apply] → Checked reachable hosts (none found). On any unchecked host, merge its settings into the dotfile config before or after the first `machine update`; the backup remains next to it.
- [OAuth sign-in is manual per host and expires after 60 days without use] → Use refreshes the token; re-run the sign-in when needed.

## Migration Plan

1. Land the change; the next `machine update` on each host with feature `opencode` links `~/.config/opencode/opencode.json`.
2. If a host had an existing `opencode.json`, merge its settings into the dotfile file (the old file stays as `opencode.json.pre-dotfiles`) and commit the merge.
3. On each host where the vault should be available, sign in once through OpenCode `/mcps` or `opencode mcp auth brain` with the member secret; verify with `opencode mcp list`.
4. Rollback: revert the branch; the next update unlinks the config file and OpenCode no longer offers the server. Stored OAuth credentials can be removed with `opencode mcp logout brain`.

## Open Questions

None. The owner requested the global configuration for all hosts and confirmed OAuth without committed secrets on 2026-12-29.
