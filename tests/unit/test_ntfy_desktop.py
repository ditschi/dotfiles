"""ntfy-desktop: token from the env files, one notification per message, unit, config.

The script is run as a program with fake `notify-send` and `ntfy` on PATH, so the tests
cover what the unit and the ntfy client really start.
"""

from __future__ import annotations

import configparser
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from package_sets import REPO

GROUP = REPO / "home/ntfy-desktop"
SCRIPT = GROUP / ".local/bin/ntfy-desktop"
UNIT = GROUP / ".config/systemd/user/ntfy-desktop.service"
CLIENT = GROUP / ".config/ntfy/client.yml"
LOADER = REPO / "home/core/.shell/common/envfiles.sh"

# Logs its arguments and whether it sees the token, prints the notification id.
FAKE_NOTIFY = """\
#!/bin/bash
{ printf '%s\\x1f' "$@"; printf '\\x1e'; } >>"$FAKE_LOG/notify"
env | grep -c '^NTFY_TOKEN=' >>"$FAKE_LOG/token-seen"
echo "${FAKE_ID:-7}"
"""
FAKE_LOGGER = """\
#!/bin/bash
printf '%s\\n' "$*" >>"$FAKE_LOG/{name}"
printenv NTFY_TOKEN >>"$FAKE_LOG/{name}-token"
exit 0
"""


@pytest.fixture
def desk(tmp_path):
    """A home with the env loader, fake tools on PATH and a runtime directory."""
    home = tmp_path / "home"
    (home / ".shell/common").mkdir(parents=True)
    (home / ".shell/common/envfiles.sh").write_text(LOADER.read_text())
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "log"
    log.mkdir()
    fakes = {"notify-send": FAKE_NOTIFY, "ntfy": FAKE_LOGGER.format(name="ntfy")}
    for name, text in fakes.items():
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)
    (tmp_path / "run").mkdir()
    env = {
        "HOME": str(home),
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "XDG_RUNTIME_DIR": str(tmp_path / "run"),
        "FAKE_LOG": str(log),
    }
    return home, log, env


def run(env, *args, **message):
    env = dict(env)
    if message:
        message.setdefault("event", "message")
        env["NTFY_RAW"] = json.dumps(message)
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    return proc.returncode, proc.stdout, proc.stderr


def notified(log: Path) -> list[list[str]]:
    """The argument lists of the notify-send calls so far."""
    path = log / "notify"
    if not path.exists():
        return []
    return [call.split("\x1f")[:-1] for call in path.read_text().split("\x1e")[:-1]]


# --- one message -----------------------------------------------------------


def test_message_becomes_a_notification_with_the_given_urgency(desk):
    _home, log, env = desk
    code, _out, err = run(
        env, "show", "critical", topic="alerts", title="Disk full", message="on nas"
    )
    assert code == 0, err
    [args] = notified(log)
    assert "--urgency=critical" in args and "--app-name=ntfy" in args
    assert args[-3:] == ["--", "Disk full", "on nas"]
    # Ubuntu's AppArmor profile of notify-send allows no action and no waiting.
    assert not any(
        arg.startswith(("--action", "--wait", "--replace-id")) for arg in args
    )


def test_topic_is_the_title_of_a_message_without_title(desk):
    _home, log, env = desk
    run(env, "show", "normal", topic="home", message="pump off")
    assert notified(log)[0][-3:] == ["--", "home", "pump off"]


def test_text_is_shown_literally(desk):
    _home, log, env = desk
    run(env, "show", "low", topic="notice", message="load <5 & rising")
    assert notified(log)[0][-1] == "load &lt;5 &amp; rising"


def test_other_events_show_nothing(desk):
    _home, log, env = desk
    code, *_ = run(env, "show", "low", topic="notice", event="message_delete")
    assert code == 0
    assert notified(log) == []


def test_unknown_urgency_is_refused(desk):
    _home, log, env = desk
    code, _out, err = run(env, "show", "loud", topic="notice", message="x")
    assert code == 2 and "loud" in err
    assert notified(log) == []


# --- link --------------------------------------------------------------------


def test_web_link_is_a_line_under_the_text(desk):
    _home, log, env = desk
    link = "https://alerts.example/r/abc?x=1&y=2"
    code, _out, err = run(
        {**env, "NTFY_TOKEN": "tk_secret"},
        "show",
        "critical",
        topic="alerts",
        message="cause: disk",
        click=link,
    )
    assert code == 0, err
    shown = "https://alerts.example/r/abc?x=1&amp;y=2"
    assert notified(log)[0][-1] == f'cause: disk\n<a href="{shown}">{shown}</a>'
    assert (log / "token-seen").read_text().split() == ["0"]


def test_link_alone_is_the_body_of_a_message_without_text(desk):
    _home, log, env = desk
    run(env, "show", "low", topic="notice", click="HTTPS://x.example/")
    assert notified(log)[0][-1] == '<a href="HTTPS://x.example/">HTTPS://x.example/</a>'


@pytest.mark.parametrize(
    "link", ["file:///etc/passwd", "javascript:alert(1)", '"><b>x', ""]
)
def test_only_web_links_are_shown(desk, link):
    _home, log, env = desk
    run(env, "show", "low", topic="notice", message="m", click=link)
    assert notified(log)[0][-1] == "m"


def test_link_cannot_break_out_of_its_markup(desk):
    _home, log, env = desk
    run(env, "show", "low", topic="notice", message="m", click='https://x/"><b>')
    body = notified(log)[0][-1]
    assert body.count("<") == 2 and "&quot;&gt;&lt;b&gt;" in body


def test_message_that_is_no_object_shows_nothing(desk):
    _home, log, env = desk
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "show", "low"],
        env={**env, "NTFY_RAW": "[1]"},
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 0 and notified(log) == []


# --- replacement -----------------------------------------------------------


def test_follow_up_replaces_the_notification(desk):
    _home, log, env = desk
    env = {**env, "FAKE_ID": "41"}
    run(env, "show", "critical", topic="alerts", message="firing", sequence_id="s1")
    code, _out, err = run(
        env,
        "show",
        "critical",
        topic="alerts",
        message="cause: disk",
        sequence_id="s1",
        click="https://alerts.example/r/abc",
    )
    assert code == 0, err
    first, second = notified(log)
    assert not any(arg.startswith("--replace-id") for arg in first)
    assert "--replace-id=41" in second and second[-1].startswith("cause: disk\n<a ")


def test_messages_without_sequence_id_are_not_replaced(desk):
    _home, log, env = desk
    run(env, "show", "low", topic="notice", message="one")
    run(env, "show", "low", topic="notice", message="two")
    assert len(notified(log)) == 2
    assert not any(a.startswith("--replace-id") for call in notified(log) for a in call)


def test_other_sequence_id_is_not_replaced(desk):
    _home, log, env = desk
    run(env, "show", "low", topic="notice", message="one", sequence_id="a")
    run(env, "show", "low", topic="notice", message="two", sequence_id="b")
    assert not any(a.startswith("--replace-id") for a in notified(log)[1])


def test_sequence_id_never_names_a_path(desk):
    _home, _log, env = desk
    run(env, "show", "low", topic="notice", message="m", sequence_id="../../escape")
    state = Path(env["XDG_RUNTIME_DIR"]) / "ntfy-desktop"
    [entry] = state.iterdir()
    assert entry.parent == state and "escape" not in entry.name
    assert not (Path(env["XDG_RUNTIME_DIR"]).parent / "escape").exists()


def test_damaged_state_is_ignored(desk):
    _home, log, env = desk
    run(env, "show", "low", topic="notice", message="one", sequence_id="s")
    [entry] = (Path(env["XDG_RUNTIME_DIR"]) / "ntfy-desktop").iterdir()
    entry.write_text("--urgency=critical")
    run(env, "show", "low", topic="notice", message="two", sequence_id="s")
    assert not any(a.startswith("--replace-id") for a in notified(log)[1])


# --- service ---------------------------------------------------------------


@pytest.mark.parametrize(
    "env_file",
    ["NTFY_TOKEN=tk_plain\n", "export OTHER=1\nexport NTFY_TOKEN=tk_plain\n"],
)
def test_service_starts_the_client_with_the_token_from_the_env_files(desk, env_file):
    home, log, env = desk
    (home / ".env").write_text(env_file)
    (home / ".env").chmod(0o600)
    code, _out, err = run(env)
    assert code == 0, err
    assert (log / "ntfy").read_text().strip() == "subscribe --from-config"
    assert (log / "ntfy-token").read_text().strip() == "tk_plain"


def test_env_local_wins(desk):
    home, log, env = desk
    for name, value in ((".env", "tk_shared"), (".env.local", "tk_local")):
        (home / name).write_text(f"NTFY_TOKEN={value}\n")
        (home / name).chmod(0o600)
    run(env)
    assert (log / "ntfy-token").read_text().strip() == "tk_local"


def test_without_token_the_service_stops_with_a_hint(desk):
    _home, log, env = desk
    code, _out, err = run(env)
    assert code == 78
    assert "NTFY_TOKEN" in err and "~/.env" in err
    assert not (log / "ntfy").exists()


def test_token_is_never_an_argument(desk):
    home, log, env = desk
    (home / ".env").write_text("NTFY_TOKEN=tk_plain\n")
    (home / ".env").chmod(0o600)
    run(env)
    assert "tk_plain" not in (log / "ntfy").read_text()


# --- unit and client configuration -----------------------------------------


def unit() -> configparser.ConfigParser:
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    parser.optionxform = str
    parser.read(UNIT)
    return parser


def test_unit_runs_only_with_the_graphical_session():
    parsed = unit()
    target = "graphical-session.target"
    assert parsed["Install"]["WantedBy"] == target
    for key in ("PartOf", "After", "Requisite"):
        assert parsed["Unit"][key] == target


def test_unit_restarts_but_not_without_a_token():
    service = unit()["Service"]
    assert service["ExecStart"] == "%h/.local/bin/ntfy-desktop"
    assert service["Restart"] == "always"
    assert service["RestartPreventExitStatus"] == "78"
    path = service["Environment"]
    assert "%h/.local/bin" in path and "%h/.local/share/mise/shims" in path


def test_client_subscribes_to_the_four_topics_with_their_urgency():
    config = yaml.safe_load(CLIENT.read_text())
    assert config["default-host"] == "https://ntfy.ditscher.me"
    urgency = {
        entry["topic"]: entry["command"].split()[-1] for entry in config["subscribe"]
    }
    assert urgency == {
        "alerts": "critical",
        "home": "normal",
        "battery": "low",
        "notice": "low",
    }


def test_client_commands_call_the_wrapper_by_its_path():
    """The unit's PATH is not the shell's; the commands do not rely on it."""
    config = yaml.safe_load(CLIENT.read_text())
    for entry in config["subscribe"]:
        assert entry["command"].startswith('"$HOME/.local/bin/ntfy-desktop" show ')


def test_client_config_holds_no_credential():
    config = yaml.safe_load(CLIENT.read_text())
    assert set(config) == {"default-host", "subscribe"}
    for entry in config["subscribe"]:
        assert set(entry) == {"topic", "command"}


def test_script_is_executable():
    assert os.access(SCRIPT, os.X_OK)
