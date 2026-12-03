"""work-net: VPN connect, watcher and status."""

from __future__ import annotations

import os
import time

import pytest

from package_sets import REPO
from work_net_helpers import stub

pytestmark = pytest.mark.usefixtures("work_net_state")


CONNECT_STUB = """#!/bin/bash
# Stub of connect_vpn.sh; MODE selects the behaviour.
case "$(cat "$STUB_DIR/mode")" in
ok) echo "INFO Establishing VPN session"; read -r pw; echo "used:$pw" >"$STUB_DIR/used" ;;
cert) read -r -p "Press [Enter]" _; read -r pw; echo "used:$pw" >"$STUB_DIR/used" ;;
gateway) echo "[ERROR] Unable to reach the gateway 'x'"; exit 1 ;;
rejected) read -r pw; echo "[ERROR] Failed to connect VPN: auth failed"; exit 1 ;;
hang) sleep 30 ;;
slow) echo "Continuing in background; pid 1"; read -r pw; sleep 30 ;;
esac
"""


@pytest.fixture
def vpn(wn, tmp_path, monkeypatch):
    osd = tmp_path / "osd"
    osd.mkdir()
    (osd / "connect_vpn.sh").write_text(CONNECT_STUB)
    (osd / "disconnect_vpn.sh").write_text("#!/bin/sh\necho disconnected\n")
    for script in osd.iterdir():
        script.chmod(0o755)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    stub(bin_dir, "sudo", '[ "$1" = -n ] && shift\nexec "$@"\n')
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("STUB_DIR", str(tmp_path))
    monkeypatch.setenv("WORK_NET_OSD_DIR", str(osd))
    monkeypatch.setattr(wn, "get_password", lambda: "s3cret")
    refreshed: list[bool] = []
    monkeypatch.setattr(wn, "kerberos_refresh", lambda auto: refreshed.append(auto))
    prefs = tmp_path / ".wifivpn/vpn_preferences.ini"
    prefs.parent.mkdir()
    prefs.write_text("USER_NAME=tester\nUSE_KEYRING=1\nUSE_NETWORKMANAGER=0\n")

    def connect(mode: str, auto: bool = True) -> int:
        (tmp_path / "mode").write_text(mode)
        return wn.vpn_connect(auto)

    wn.connect, wn.prefs, wn.refreshed, wn.stub_dir = (
        connect,
        prefs,
        refreshed,
        tmp_path,
    )
    return wn


def test_vpn_connect_uses_the_env_password_without_keyring(vpn, capsys):
    assert vpn.connect("ok") == 0
    assert (vpn.stub_dir / "used").read_text() == "used:s3cret\n"
    assert vpn.prefs.read_text().splitlines() == [
        "USER_NAME=tester",
        "USE_NETWORKMANAGER=0",
        "USE_KEYRING=0",
    ]
    out = capsys.readouterr().out
    assert "Establishing VPN session" in out and "s3cret" not in out
    assert vpn.refreshed == [True]
    log_text = (vpn.state_dir() / "work-net.log").read_text()
    assert "| INFO Establishing VPN session" in log_text and "VPN connected" in log_text
    assert "s3cret" not in log_text


def test_log_file_is_capped(wn, monkeypatch):
    monkeypatch.setattr(wn, "LOG_MAX_BYTES", 100)
    for index in range(20):
        wn.log(f"line {index}")
    assert (wn.state_dir() / "work-net.log.1").exists()
    assert (wn.state_dir() / "work-net.log").stat().st_size < 200


def test_log_and_lock_are_private_under_a_loose_umask(wn):
    old = os.umask(0o002)
    try:
        wn.log("hello")
        with wn.guard().locked():
            pass
    finally:
        os.umask(old)
    for name in ("work-net.log", "guard.lock"):
        assert (wn.state_dir() / name).stat().st_mode & 0o777 == 0o600


def test_certificate_prompt_does_not_block(vpn):
    assert vpn.connect("cert") == 0
    assert (vpn.stub_dir / "used").read_text() == "used:s3cret\n"


def test_unreachable_gateway_is_not_counted(vpn):
    assert vpn.connect("gateway") == 1
    assert vpn.guard().describe() == "ok"


def test_rejected_vpn_password_is_counted(vpn):
    assert vpn.connect("rejected") == 1
    assert vpn.guard().describe().startswith("1 rejected password")


def test_missing_sudo_rule_is_not_counted(vpn):
    stub(vpn.stub_dir / "bin", "sudo", 'echo "sudo: a password is required"\nexit 1\n')
    assert vpn.connect("ok") == 1
    assert vpn.guard().describe() == "ok"
    assert vpn.notes


def test_hanging_connect_is_stopped_and_not_counted(vpn, monkeypatch):
    monkeypatch.setattr(vpn, "VPN_CONNECT_TIMEOUT", 0.5)
    started = time.monotonic()
    assert vpn.connect("hang") == 1
    assert time.monotonic() - started < 10
    assert vpn.guard().describe() == "ok"


def test_automatic_connect_is_done_when_the_tunnel_is_up(vpn, monkeypatch):
    monkeypatch.setattr(vpn, "VPN_CONNECT_TIMEOUT", 3)
    monkeypatch.setattr(vpn, "default_realm", lambda: "EXAMPLE.COM")
    monkeypatch.setattr(vpn, "kdc_reachable", lambda realm: True)
    started = time.monotonic()
    assert vpn.connect("slow", auto=True) == 0
    assert time.monotonic() - started < 5
    assert vpn.guard().describe() == "ok" and vpn.refreshed == [True]


def test_tunnel_up_without_kdc_is_not_done(vpn, monkeypatch):
    monkeypatch.setattr(vpn, "VPN_CONNECT_TIMEOUT", 2)
    monkeypatch.setattr(vpn, "default_realm", lambda: "EXAMPLE.COM")
    monkeypatch.setattr(vpn, "kdc_reachable", lambda realm: False)
    assert vpn.connect("slow", auto=True) == 1


def test_manual_connect_waits_for_the_script_after_the_tunnel_is_up(wn):
    result = wn.run_lines(
        ["sh", "-c", "echo 'Continuing in background'; sleep 2; exit 3"],
        timeout=1,
        input="",
        on_line=lambda line: None,
        ready=lambda lines: bool(lines),
        wait_after_ready=True,
    )
    assert result.ok and not result.timed_out


def test_stopped_guard_blocks_automatic_connect_only(vpn):
    vpn.guard().record("locked", "s3cret")
    assert vpn.connect("ok", auto=True) == 0
    assert not (vpn.stub_dir / "used").exists()
    assert vpn.connect("ok", auto=False) == 0
    assert (vpn.stub_dir / "used").exists()


def _facts(wn, **changes):
    base = dict(
        network=True,
        kdc=False,
        client=False,
        connecting=False,
        paused=False,
        guard="ok",
        since_event=100.0,
    )
    return wn.Facts(**{**base, **changes})


@pytest.mark.parametrize(
    "changes, action",
    [
        ({"kdc": True}, "kerberos"),
        ({"network": False}, "wait"),
        ({}, "connect"),
        ({"client": True, "since_event": 10.0}, "wait"),
        ({"connecting": True, "since_event": 10.0}, "wait"),
        ({"client": True, "since_event": 50.0}, "connect"),
        ({"paused": True}, "wait"),
        ({"guard": "stopped: the account is locked"}, "wait"),
    ],
)
def test_decide(wn, changes, action):
    assert wn.decide(_facts(wn, **changes))[0] == action


def test_watcher_debounces_a_burst_into_one_check(wn):
    acts: list[str] = []
    watcher = wn.Watcher(lambda since: _facts(wn), lambda a, r: acts.append(a), 0.0)
    watcher.check(0.0)
    for t in (10.0, 11.0, 12.0):
        watcher.on_event("network", t)
        assert not watcher.due(t + 1)
    assert watcher.due(15.0)
    watcher.check(15.0)
    assert acts == ["connect", "connect"] and not watcher.due(16.0)


def test_watcher_waits_for_the_own_reconnect_then_connects(wn):
    state = {"client": True}
    acts: list[str] = []
    watcher = wn.Watcher(
        lambda since: _facts(wn, client=state["client"], since_event=since),
        lambda a, r: acts.append(a),
        0.0,
    )
    watcher.on_event("wake", 0.0)
    assert watcher.check(3.0)[0] == "wait"
    assert not watcher.due(7.0) and watcher.due(8.0)
    assert watcher.check(8.0)[0] == "wait"
    assert acts == ["wait"]
    assert watcher.check(43.0)[0] == "wait" and watcher.recheck_at == 46.0
    assert watcher.check(46.0)[0] == "connect"


def test_watcher_connects_as_soon_as_the_client_gave_up(wn):
    state = {"client": True}
    watcher = wn.Watcher(
        lambda since: _facts(wn, client=state["client"], since_event=since),
        lambda a, r: None,
        0.0,
    )
    watcher.on_event("wake", 0.0)
    assert watcher.check(3.0)[0] == "wait"
    state["client"] = False
    assert watcher.due(8.0) and watcher.check(8.0)[0] == "connect"


def test_watcher_ticks_every_2_minutes(wn):
    watcher = wn.Watcher(lambda since: _facts(wn, kdc=True), lambda a, r: None, 0.0)
    watcher.check(0.0)
    assert not watcher.due(119.0) and watcher.due(120.0)


@pytest.mark.parametrize(
    "line, kind",
    [
        (
            "/org/freedesktop/login1: org.freedesktop.login1.Manager.PrepareForSleep "
            "(false,)",
            "wake",
        ),
        (
            "/org/freedesktop/login1: org.freedesktop.login1.Manager.PrepareForSleep "
            "(true,)",
            None,
        ),
        (
            "/org/freedesktop/NetworkManager: org.freedesktop.NetworkManager."
            "StateChanged (uint32 70,)",
            "network",
        ),
        (
            "/org/freedesktop/NetworkManager/Devices/4: org.freedesktop.DBus."
            "Properties.PropertiesChanged ('org.freedesktop.NetworkManager.Device."
            "Wireless', {'LastScan': <int64 1>}, @as [])",
            None,
        ),
    ],
)
def test_parse_event(wn, line, kind):
    assert wn.parse_event(line) == kind


def test_ended_monitor_is_restarted(wn):
    events: list[str] = []
    line = (
        "/org/freedesktop/NetworkManager: org.freedesktop.NetworkManager."
        "StateChanged (uint32 70,)"
    )
    wn.follow(["echo", line], events.append, sleep=lambda s: None, rounds=2)
    assert events == ["network", "network", "network", "network"]


def test_dry_run_only_prints(wn, monkeypatch, capsys):
    acted: list[str] = []
    monkeypatch.setattr(wn, "gather", lambda since: _facts(wn))
    monkeypatch.setattr(wn, "act", lambda a, r: acted.append(a))
    assert wn.vpn_check(dry_run=True) == 0
    assert (
        capsys.readouterr().out == "would connect the VPN: work network not reachable\n"
    )
    assert acted == []


def test_manual_disconnect_pauses_until_wake(vpn, capsys):
    assert vpn.vpn_disconnect() == 0
    assert "disconnected" in capsys.readouterr().out
    assert vpn.pause_marker().exists()
    watcher = vpn.Watcher(lambda since: _facts(vpn), lambda a, r: None, 0.0)
    watcher.on_event("wake", 1.0)
    assert not vpn.pause_marker().exists()


def test_manual_connect_ends_the_pause(vpn):
    vpn.vpn_disconnect()
    assert vpn.connect("ok", auto=False) == 0
    assert not vpn.pause_marker().exists()


def test_vpn_aliases_use_work_net():
    source = (REPO / "home/work/.shell/work/common/environment.sh").read_text()
    assert "alias vpn-pw='work-net vpn connect'" in source
    assert "alias osd-vpn-disconnect='work-net vpn disconnect'" in source


@pytest.mark.parametrize("days, shown", [(12, True), (25, False)])
def test_certificate_notice_once_a_day(wn, monkeypatch, days, shown):
    monkeypatch.setattr(wn, "cert_days_left", lambda: days)
    wn.cert_notice()
    wn.cert_notice()
    assert len(wn.notes) == (1 if shown else 0)
    if shown:
        assert "12 days" in wn.notes[0] and "osd-wifivpn-enroll" in wn.notes[0]


def test_status_shows_the_vpn(vpn, monkeypatch, capsys):
    monkeypatch.setattr(vpn, "current_ticket", lambda: None)
    monkeypatch.setattr(vpn, "default_realm", lambda: None)
    monkeypatch.setattr(vpn, "cert_days_left", lambda: 30)
    vpn.vpn_disconnect()
    capsys.readouterr()
    vpn.status()
    out = capsys.readouterr().out
    assert "VPN client:" in out and "paused until login or wake" in out
    assert "30 days left" in out
