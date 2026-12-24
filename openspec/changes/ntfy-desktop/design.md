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
- The client runs the command of a subscription and waits for it before it handles the next message, so the messages of a topic are shown in their order.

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

The message's link is a link line under the text, not an action of the notification. Ubuntu 26.04 confines `/usr/bin/notify-send` with the AppArmor profile `/etc/apparmor.d/notify-send` (package `apparmor`), which allows only the D-Bus calls `GetServerInformation` and `Notify`: `notify-send` cannot ask for the server's capabilities and then prints "Actions are not supported by this notifications server", and it could not receive the click either (seen on the ThinkPad L13 on 2026-12-24, after the first rollout). Rejected: an own D-Bus client in the wrapper (more code, one waiting process per open notification) and a local AppArmor override through Ansible (root, and it loosens a distribution safeguard for every user of `notify-send`). The first version of this change used an action and a waiting `notify-send`; it was replaced before the change was archived (owner decision, 2026-12-24).

## Assumptions

Technical choices of this design. They are the agent's, made to fulfil the decision above; the owner has not been asked about each one.

- **One wrapper, two modes.** `~/.local/bin/ntfy-desktop` without arguments is the service: it reads the token and replaces itself with `ntfy subscribe --from-config`. `ntfy-desktop show <urgency>` is the command of each subscription and shows one message. The model is `ssh-tunnel` (wrapper plus unit, tested through the script's functions).
- **Token through the shell's env loader.** The service mode sources `~/.shell/common/envfiles.sh` in a `bash` child and reads `NTFY_TOKEN`, the way `git-credential-env` reads its variable. This keeps one definition of the env file formats (spec `env-files`) and works with files that hold `export` lines, which `EnvironmentFile=` would not. The token reaches the client only as an environment variable.
- **Missing token stops the unit.** Without `NTFY_TOKEN` the wrapper exits with 78 and a hint; the unit does not restart on 78. Otherwise the client would run without a token and log `403` forever. `machine update` starts the unit again (it runs `systemctl --user enable --now`), so the update that pulls the token also starts the service.
- **Topics and urgencies in `client.yml`.** `~/.config/ntfy/client.yml` is the client's own configuration: server, one subscription per topic, and the urgency as the argument of the command. Changing a topic or urgency is a one-line edit there.
- **Bound to the graphical session.** The unit is wanted by `graphical-session.target`, is part of it and requires it to be active (`Requisite=`), so it never runs without a session to show notifications in, for example when `machine update` runs over SSH while nobody is logged in.
- **Replacement by sequence id.** The handler remembers the notification id per `sequence_id` in `$XDG_RUNTIME_DIR/ntfy-desktop/` and shows a later message with the same sequence id with `--replace-id`. The file name is a hash of the sequence id; the state is gone after a reboot, which only means that a follow-up after a reboot shows as a new notification.
- **Text is shown literally.** The body is escaped for notification markup, so `<`, `>` and `&` in a message cannot change how it is rendered.

## Alternatives considered

- **No client, a Python script that reads the server's JSON stream.** Not chosen: it would remove the install, but reconnecting, keep-alive handling and authentication would be own code; the owner accepted the ntfy client.
- **Token in `client.yml`.** Rejected: the file is a dotfile in a public repository.

## Risks / Trade-offs

- A long message can push the link line out of the pop-up's visible lines; it is then reached by expanding the notification or in the notification centre.
- A running unit keeps the token and configuration it started with; after a changed token or `client.yml` it has to be restarted by hand (`systemctl --user restart ntfy-desktop`), which the docs say.
- Messages that arrive while the laptop is off or asleep are not shown later. Accepted: the phone gets every message.
- The repository is public and now names the ntfy server and its topic names. The server denies anonymous access and the host name is public DNS already, so nothing can be read or published with that knowledge alone.
- The client version follows the lock workflow and may run ahead of the server. The subscribe API has been stable across 2.x; a failing update shows as a failing unit.

## Migration Plan

No host has an ntfy client or `~/.config/ntfy/client.yml` today, so there is nothing to clean up.

Rollout on the ThinkPad L13: the owner creates the token and adds the line `NTFY_TOKEN=…` to the notes of `env/groups/private-desktop`; then `machine update` (it pulls the env files before it enables the unit), check `systemctl --user status ntfy-desktop`, publish a test message to `notice`.

Undo: remove `ntfy-desktop` from the host file and run `machine update`; it disables the unit, unlinks the group and removes the client. Delete the token in the ntfy web app.
