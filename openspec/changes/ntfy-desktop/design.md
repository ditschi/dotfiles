# Design

## Context

The homelab's ntfy server (`https://ntfy.ditscher.me`, ntfy 2.38.4) denies anonymous access. Its pushes are split into four topics: `alerts` (outages and diagnosed infrastructure alerts), `home` (house technology), `battery` and `notice` (slow capacity warnings). A diagnosed alert arrives as two messages with the same `sequence_id` in the same topic: the first at once, the second about a minute later with the cause and a `click` link to the report. On the phone the second replaces the first.

How the hosts are set up today (checked read-only on 2026-12-24):

- `ditschi-ThinkPad-L13-Yoga-Gen-2` is the only host file with context `private` and device `desktop`. Ubuntu 26.04.1, session niri with the Dux Modular Shell. `dms.service` owns `org.freedesktop.Notifications` and reports the capabilities `persistence`, `body`, `body-markup`, `body-hyperlinks`, `actions`, `inline-reply`. `/usr/bin/notify-send` 0.8.8 is installed. `graphical-session.target` is active in the niri session; linger is on.
- No ntfy client is installed there (the apt package `ntfy` 2.11.0 is a candidate, not installed); there is no `~/.config/ntfy/`. So there is nothing to clean up or migrate.
- `~/.env` on that host contains an `export` line, so it is a file the shell loader sources. systemd's `EnvironmentFile=` cannot read such a file.

Checked with ntfy 2.39.0, and end to end with the locked 2.38.4, against a local throwaway server on 2026-12-24:

- `ntfy subscribe --from-config` takes the token from the environment variable `NTFY_TOKEN`; a token in `client.yml` is not needed.
- Without a valid token the client keeps running and logs `403 forbidden` on every retry; it does not exit.
- `$NTFY_RAW` holds the message JSON with `sequence_id` and `click` when the message has them.
- The client runs the command of a subscription and waits for it before it handles the next message. A command that ends with `&` returns at once.

## Goals / Non-Goals

**Goals:**

- Messages of the four topics appear as desktop notifications without a browser, in any graphical session of the host (niri, GNOME, COSMIC).
- No secret in the repository, in a unit file or on a command line.
- Everything in user space: no root, no Ansible role.

**Non-Goals:**

- No notification daemon: the session provides one (DMS, GNOME Shell, COSMIC).
- No message history or catch-up of messages that arrived while the laptop was off; the phone and the ntfy web app have the history.
- No rendering of ntfy tags, attachments, action buttons or priorities; the urgency follows the topic.
- No change to the ntfy server or to the homelab repository.

## Decisions

The ntfy command-line client runs as a systemd user service and hands each message to the desktop's notification service through `notify-send`; the setup lives in the dotfiles, not in the homelab repository, because machine setup lives here (owner decision, 2026-12-24).

The access token is one for the ntfy user `chris`, created in the ntfy web app (Account, Access tokens, label `l13-desktop`) and stored as `NTFY_TOKEN` in the Bitwarden item `env/groups/private-desktop`, so `machine env pull` brings it to every private desktop and it can be revoked on its own. A dedicated read-only ntfy user and a token kept only in `~/.env.local` were the alternatives (owner decision, 2026-12-24).

The feature is optional on private desktops and excluded for work, on servers and in containers; this change selects it for `ditschi-ThinkPad-L13-Yoga-Gen-2`, the only private desktop today. Later private desktops select it in `machine setup` (owner decision, 2026-12-24).

The client is installed by `mise` from the GitHub release of `binwiederhier/ntfy`, pinned in `mise.lock`: no root, a current version, and the same way as every other user tool. The apt package `ntfy` 2.11.0 of Ubuntu 26.04 was rejected: it needs root and Ansible, is far behind the server (2.38.4) and brings the server and its system unit along (owner decision, 2026-12-24).

## Assumptions

Technical choices of this design. They are the agent's, made to fulfil the decision above; the owner has not been asked about each one.

- **One wrapper, two modes.** `~/.local/bin/ntfy-desktop` without arguments is the service: it reads the token and replaces itself with `ntfy subscribe --from-config`. `ntfy-desktop show <urgency>` is the command of each subscription and shows one message. The model is `ssh-tunnel` (wrapper plus unit, tested through the script's functions).
- **Token through the shell's env loader.** The service mode sources `~/.shell/common/envfiles.sh` in a `bash` child and reads `NTFY_TOKEN`, the way `git-credential-env` reads its variable. This keeps one definition of the env file formats (spec `env-files`) and works with files that hold `export` lines, which `EnvironmentFile=` would not. The token reaches the client only as an environment variable.
- **Missing token stops the unit.** Without `NTFY_TOKEN` the wrapper exits with 78 and a hint; the unit does not restart on 78. Otherwise the client would run without a token and log `403` forever. `machine update` starts the unit again (it runs `systemctl --user enable --now`), so the update that pulls the token also starts the service.
- **Topics and urgencies in `client.yml`.** `~/.config/ntfy/client.yml` is the client's own configuration: server, one subscription per topic, and the urgency as the argument of the command. Changing a topic or urgency is a one-line edit there.
- **Bound to the graphical session.** The unit is wanted by `graphical-session.target`, is part of it and requires it to be active (`Requisite=`), so it never runs without a session to show notifications in, for example when `machine update` runs over SSH while nobody is logged in.
- **Click opens the link.** For a message with an `http(s)` `click` link, `notify-send` gets the default action and waits; when the action is invoked, the handler opens the link with `xdg-open`. Other URL schemes are ignored, because the link is message content. Because the handler waits as long as the notification exists, each subscription command ends with `&`; the client would otherwise handle no further message until the notification is closed.
- **Replacement by sequence id.** The handler remembers, per `sequence_id`, the notification id and the waiting `notify-send` in `$XDG_RUNTIME_DIR/ntfy-desktop/`. A later message with the same sequence id is shown with `--replace-id`, and the first waiting `notify-send` is ended, so one click opens one link, the newer one. The file name is a hash of the sequence id; the state is gone after a reboot, which only means that a follow-up after a reboot shows as a new notification.
- **Text is shown literally.** The body is escaped for notification markup, so `<`, `>` and `&` in a message cannot change how it is rendered.

## Alternatives considered

- **No client, a Python script that reads the server's JSON stream.** Not chosen: it would remove the install, but reconnecting, keep-alive handling and authentication would be own code; the owner accepted the ntfy client.
- **Link in the notification body instead of an action.** Simpler (no waiting process), but the pop-up shows only the first lines of a long diagnosis text, so the link at the end would be hidden.
- **Token in `client.yml`.** Rejected: the file is a dotfile in a public repository.

## Risks / Trade-offs

- A waiting `notify-send` process exists per notification with a link until that notification is closed. They belong to the unit and end with it; the number is bounded by the notifications that are still open.
- Two messages with the same sequence id that arrive within the same moment are shown as two notifications, because the second handler starts before the first one knows its notification id. Accepted: a follow-up comes about a minute after its alert.
- A running unit keeps the token and configuration it started with; after a changed token or `client.yml` it has to be restarted by hand (`systemctl --user restart ntfy-desktop`), which the docs say.
- Messages that arrive while the laptop is off or asleep are not shown later. Accepted: the phone gets every message.
- The repository is public and now names the ntfy server and its topic names. The server denies anonymous access and the host name is public DNS already, so nothing can be read or published with that knowledge alone.
- The client version follows the lock workflow and may run ahead of the server. The subscribe API has been stable across 2.x; a failing update shows as a failing unit.

## Migration Plan

No host has an ntfy client or `~/.config/ntfy/client.yml` today, so there is nothing to clean up.

Rollout on the ThinkPad L13: the owner creates the token and adds the line `NTFY_TOKEN=…` to the notes of `env/groups/private-desktop`; then `machine update` (it pulls the env files before it enables the unit), check `systemctl --user status ntfy-desktop`, publish a test message to `notice`.

Undo: remove `ntfy-desktop` from the host file and run `machine update`; it disables the unit, unlinks the group and removes the client. Delete the token in the ntfy web app.
