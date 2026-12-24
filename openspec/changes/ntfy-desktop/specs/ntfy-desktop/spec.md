# Spec Delta

## Purpose

Shows the push messages of the owner's ntfy server as desktop notifications on hosts with the feature `ntfy-desktop`, without a browser.

## ADDED Requirements

### Requirement: Private desktops only
The feature `ntfy-desktop` SHALL be optional on private desktops and excluded for work, on servers and in containers.

#### Scenario: Private desktop
- **WHEN** setup lists the features on a private desktop
- **THEN** `ntfy-desktop` is offered and not preselected

#### Scenario: Work host or server
- **WHEN** setup lists the features on a work desktop or a private server
- **THEN** `ntfy-desktop` is not offered

### Requirement: Client installed for the user
On a host with the feature, the ntfy command-line client SHALL be installed by `mise` as a tool of the group `ntfy-desktop`, with version and checksums pinned in the repository's lockfile. No package SHALL be installed with root for it.

#### Scenario: Update on a host with the feature
- **WHEN** `machine update` runs on a host that selected `ntfy-desktop`
- **THEN** `ntfy` is available from `mise` in the pinned version

#### Scenario: Feature deselected
- **WHEN** the host drops `ntfy-desktop` and `machine update` runs
- **THEN** the client is removed and the unit `ntfy-desktop.service` is disabled, with no enable link left

### Requirement: Service runs with the graphical session
A systemd user unit `ntfy-desktop.service` SHALL keep the client subscribed while a graphical session of the user runs, SHALL restart it after every exit, and SHALL NOT run without a graphical session. `machine update` SHALL enable it on hosts with the feature.

#### Scenario: Login
- **WHEN** the user logs in to a graphical session on a host with the feature
- **THEN** the unit starts without manual action

#### Scenario: Update over SSH without a session
- **WHEN** `machine update` enables the unit while no graphical session runs
- **THEN** the unit is enabled and does not run until the next graphical login

#### Scenario: Client exits
- **WHEN** the client exits, for example after a network error it does not recover from
- **THEN** the unit starts it again after the restart delay

### Requirement: Token from the env files
The service SHALL read the access token as `NTFY_TOKEN` from the env files the shell loads (`~/.env`, `~/.env.host`, `~/.env.local`) and SHALL pass it to the client only through the environment. The token SHALL NOT be stored in the repository, in a unit file, in the client configuration or on a command line.

#### Scenario: Token in a sourced env file
- **WHEN** `~/.env` contains `export` lines and sets `NTFY_TOKEN`
- **THEN** the client subscribes with that token

#### Scenario: Token overridden locally
- **WHEN** `~/.env` and `~/.env.local` both set `NTFY_TOKEN`
- **THEN** the value from `~/.env.local` is used

### Requirement: Missing token stops the service with a hint
Without `NTFY_TOKEN` the service SHALL exit with a message that names the variable and the env files, and the unit SHALL NOT restart it until it is started again.

#### Scenario: Feature selected before the token exists
- **WHEN** the unit starts and no env file sets `NTFY_TOKEN`
- **THEN** the unit fails once, its log names `NTFY_TOKEN`, and no client runs

#### Scenario: Token added later
- **WHEN** the token was added to an env file and `machine update` runs in the graphical session
- **THEN** the unit is started and the client subscribes

### Requirement: Topics and urgency
The client SHALL subscribe to the topics `alerts`, `home`, `battery` and `notice` on `https://ntfy.ditscher.me`. A message SHALL be shown with the urgency of its topic: `alerts` critical, `home` normal, `battery` and `notice` low.

#### Scenario: Outage alert
- **WHEN** a message arrives in `alerts`
- **THEN** a notification with urgency critical is shown

#### Scenario: Capacity notice
- **WHEN** a message arrives in `notice`
- **THEN** a notification with urgency low is shown

### Requirement: Notification content
A notification SHALL carry the message's title, or the topic name when the message has no title, and the message text as its body. The text SHALL be shown literally: characters that the notification markup treats specially SHALL NOT change the rendering.

#### Scenario: Message without a title
- **WHEN** a message without a title arrives in `home`
- **THEN** the notification's title is `home`

#### Scenario: Text with markup characters
- **WHEN** the message text is `load <5 & rising`
- **THEN** the notification shows exactly that text

### Requirement: Click opens the message link
For a message with an `http` or `https` click link, activating the notification SHALL open that link in the default browser. A link with another scheme SHALL NOT be opened. Showing a notification SHALL NOT delay later messages.

#### Scenario: Diagnosed alert
- **WHEN** a message with the click link `https://alerts.home.ditscher.me/r/abc` is shown and the user clicks the notification
- **THEN** the default browser opens that address

#### Scenario: Other scheme
- **WHEN** a message carries the click link `file:///etc/passwd`
- **THEN** the notification is shown without an action and nothing is opened

#### Scenario: Open notification and a new message
- **WHEN** a critical notification with a link stays open and another message arrives
- **THEN** the second notification is shown at once

### Requirement: Follow-up replaces the first notification
A message with the sequence id of an earlier message of the same session SHALL replace that message's notification instead of adding a second one, and a click SHALL then open only the link of the newer message.

#### Scenario: Diagnosis follows the alert
- **WHEN** an alert with sequence id `s1` is shown and a minute later a message with sequence id `s1` and a report link arrives
- **THEN** one notification remains, with the second message's text, and a click opens the report link once

#### Scenario: Message without a sequence id
- **WHEN** two messages without a sequence id arrive
- **THEN** two notifications are shown
