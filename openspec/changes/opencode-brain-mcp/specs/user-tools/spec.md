# Spec Delta

## ADDED Requirements

### Requirement: OpenCode registers the brain MCP server
The `opencode` dotfile group SHALL provide a global OpenCode configuration that registers the remote MCP server `brain` at `https://brain.home.ditscher.me/mcp`, so every OpenCode project and session on a host with the feature `opencode` sees it. The configuration SHALL NOT contain credentials.

#### Scenario: Host with opencode feature
- **WHEN** `machine setup` or `machine update` runs on a host with the feature `opencode`
- **THEN** `~/.config/opencode/opencode.json` links to the group file and registers the remote server `brain` with the vault URL

#### Scenario: Configuration contains no secret
- **WHEN** the tracked OpenCode configuration is inspected
- **THEN** it contains only the server type and URL, with no token, password or member secret

### Requirement: Brain MCP sign-in is per host
OAuth sign-in for the `brain` server SHALL happen interactively on each host through OpenCode and SHALL require the user's member secret; a host without a completed sign-in SHALL NOT connect to the vault.

#### Scenario: First use on a host
- **WHEN** the user opens `/mcps` or runs `opencode mcp auth brain` on a newly updated host
- **THEN** OpenCode starts the OAuth flow and the user approves it with the member secret from Bitwarden

#### Scenario: Host without sign-in
- **WHEN** OpenCode starts on a host where nobody approved the server
- **THEN** the server is configured but not connected and no vault data is accessible
