# Spec Delta

## ADDED Requirements

### Requirement: OpenCode registers the brain MCP server
The `opencode` dotfile group SHALL provide a global OpenCode configuration that registers the remote MCP server `brain` at `https://brain.home.ditscher.me/mcp`, so every OpenCode project and session on a host with the feature `opencode` sees it. The configuration SHALL NOT contain credentials.

#### Scenario: Host with opencode feature
- **WHEN** `machine setup` or `machine update` runs on a host with the feature `opencode`
- **THEN** `~/.config/opencode/opencode.json` links to the group file and registers the remote server `brain` with the vault URL

#### Scenario: Configuration contains no secret
- **WHEN** the tracked OpenCode configuration is inspected
- **THEN** it contains only the default model, the server type and URL, with no token, password or member secret

### Requirement: Brain MCP sign-in is per host
OAuth sign-in for the `brain` server SHALL happen interactively on each host through OpenCode and SHALL require the user's member secret; a host without a completed sign-in SHALL NOT connect to the vault.

#### Scenario: First use on a host
- **WHEN** the user opens `/mcps` or runs `opencode mcp auth brain` on a newly updated host
- **THEN** OpenCode starts the OAuth flow and the user approves it with the member secret from Bitwarden

#### Scenario: Host without sign-in
- **WHEN** OpenCode starts on a host where nobody approved the server
- **THEN** the server is configured but not connected and no vault data is accessible

### Requirement: OpenCode defaults to Claude Opus through Claude Agent
The global OpenCode configuration SHALL set the default model to `claude-agent/opus`, so new sessions on a host where Claude Agent is connected use Claude Opus through the Claude subscription. The configuration SHALL contain no Claude credentials.

#### Scenario: Host with connected Claude Agent
- **WHEN** the user starts a new session on a host with the feature `opencode` and a connected Claude Agent provider
- **THEN** the session uses the `claude-agent/opus` model instead of the provider fallback

#### Scenario: Claude Agent unavailable
- **WHEN** Claude Agent is not installed, not logged in or not connected on a host
- **THEN** OpenCode falls back to another available supported model and the configuration does not fail

### Requirement: Claude Agent sign-in is per host
Claude subscription use through `claude-agent` SHALL rely on a local Claude Code login on each host and a connected Claude Agent provider in OpenCode; credentials SHALL NOT be stored in the dotfiles.

#### Scenario: First use on a host
- **WHEN** the user wants the Claude subscription as default on a host with the feature `claude-code`
- **THEN** the user runs `claude auth login`, connects Claude Agent through `/connect` or `opencode auth login claude-agent`, and `opencode models` lists `claude-agent/opus`
