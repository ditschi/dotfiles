## MODIFIED Requirements

### Requirement: Ghostty over ssh
Ghostty sessions from the dotfile group `niri` SHALL make ssh logins usable on hosts without Ghostty's terminfo: the remote session SHALL get `TERM=xterm-256color`, while DMS's other shell integration choices are kept. This SHALL also hold in a zsh that replaced the shell Ghostty started, for example after `reload`, `machine update` or the bash handoff.

#### Scenario: Host without Ghostty terminfo
- **WHEN** the user types in zsh with autosuggestions over ssh on a host that had no `xterm-ghostty` terminfo
- **THEN** suggestions and deletions are drawn without leftover characters

#### Scenario: Host that lost an installed terminfo
- **WHEN** the user logs in over ssh to a host whose `xterm-ghostty` terminfo was installed earlier and has since been removed, such as an updated Home Assistant app container
- **THEN** the login opens a shell with `TERM=xterm-256color`

#### Scenario: Shell replaced with exec zsh
- **WHEN** the user runs `ssh` in Ghostty from a zsh that replaced the shell Ghostty started
- **THEN** the remote session gets `TERM=xterm-256color`, not `xterm-ghostty`
