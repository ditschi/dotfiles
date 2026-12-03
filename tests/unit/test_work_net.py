"""work-net: failure guard, Kerberos refresh and the work shell start."""

from __future__ import annotations

import subprocess
import time

import pytest

from package_sets import REPO
from work_net_helpers import stub

pytestmark = pytest.mark.usefixtures("work_net_state")


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


def _guard(wn, clock):
    return wn.Guard(wn.state_dir(), clock)


def test_network_errors_are_not_counted(wn):
    stop = _guard(wn, Clock())
    stop.record("network", "pw")
    stop.record("timeout", "pw")
    assert stop.blocked("pw") is None and stop.describe() == "ok"


def test_two_rejections_15_minutes_apart_stop(wn):
    clock = Clock()
    stop = _guard(wn, clock)
    stop.record("rejected", "stale")
    clock.now += 15 * 60
    assert stop.blocked("stale") is None
    stop.record("rejected", "stale")
    assert stop.blocked("stale").startswith("stopped: the password was rejected")
    assert len(wn.notes) == 1 and "kinit-pw" in wn.notes[0]


def test_second_attempt_waits_15_minutes(wn):
    clock = Clock()
    stop = _guard(wn, clock)
    stop.record("rejected", "stale")
    clock.now += 14 * 60
    assert stop.blocked("stale") == "waiting 15 minutes after a rejected password"


def test_unknown_failures_count_like_rejections(wn):
    clock = Clock()
    stop = _guard(wn, clock)
    stop.record("unknown", "pw")
    clock.now += 16 * 60
    stop.record("unknown", "pw")
    assert stop.blocked("pw").startswith("stopped")


@pytest.mark.parametrize("outcome", ["locked", "expired"])
def test_locked_or_expired_stop_at_once(wn, outcome):
    stop = _guard(wn, Clock())
    stop.record(outcome, "pw")
    assert stop.blocked("pw").startswith("stopped")
    assert wn.notes


def test_changed_password_resets_the_guard(wn):
    stop = _guard(wn, Clock())
    stop.record("locked", "old")
    assert stop.blocked("new") is None
    assert stop.blocked("old") is None


def test_manual_reset_and_a_manual_failure_counts_again(wn):
    clock = Clock()
    stop = _guard(wn, clock)
    stop.record("rejected", "pw")
    clock.now += 16 * 60
    stop.record("rejected", "pw")
    stop.reset("manual run")
    assert stop.blocked("pw") is None
    stop.record("rejected", "pw")
    assert stop.blocked("pw") == "waiting 15 minutes after a rejected password"


def test_guard_file_is_private_and_holds_no_password(wn):
    stop = _guard(wn, Clock())
    stop.record("rejected", "secret-value")
    path = wn.state_dir() / "guard.json"
    assert path.stat().st_mode & 0o777 == 0o600
    assert "secret-value" not in path.read_text()


def test_guard_lock_serialises_access(wn):
    import threading

    first, second = _guard(wn, Clock()), _guard(wn, Clock())
    entered = threading.Event()

    def contender() -> None:
        with second.locked():
            entered.set()

    with first.locked():
        thread = threading.Thread(target=contender)
        thread.start()
        assert not entered.wait(0.3)
    assert entered.wait(5)
    thread.join()


# --- Kerberos -----------------------------------------------------------------

KLIST = """Ticket cache: FILE:/tmp/krb5cc_1
Default principal: USER@EXAMPLE.COM

Valid starting     Expires            Service principal
{start}  {end}  krbtgt/EXAMPLE.COM@EXAMPLE.COM
        renew until {renew}
{start}  {end}  HTTP/proxy.example.com@EXAMPLE.COM
"""


def _klist_text(start: float, end: float, renew: float) -> str:
    def fmt(epoch: float) -> str:
        return time.strftime("%m/%d/%y %H:%M:%S", time.localtime(epoch))

    return KLIST.format(start=fmt(start), end=fmt(end), renew=fmt(renew))


def test_parse_klist_reads_the_tgt_of_the_default_principal(wn):
    now = int(time.time())
    ticket = wn.parse_klist(_klist_text(now, now + 3600, now + 7200))
    assert ticket.principal == "USER@EXAMPLE.COM"
    assert ticket.expires == now + 3600 and ticket.renew_until == now + 7200
    assert wn.parse_klist("klist: No credentials cache found\n") is None


def test_klist_runs_in_the_c_locale(wn, monkeypatch):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen.update(kwargs)
        return wn.Result(1)

    monkeypatch.setattr(wn, "run", fake_run)
    assert wn.current_ticket() is None
    assert seen["env"] == {"LC_ALL": "C"}


@pytest.mark.parametrize(
    "stderr, outcome",
    [
        ("kinit: Cannot contact any KDC for realm 'X' while getting", "network"),
        ("kinit: Password incorrect while getting initial credentials", "rejected"),
        ("kinit: Client's credentials have been revoked while getting", "locked"),
        ("kinit: Password has expired while getting initial credentials", "expired"),
        ("kinit: something new", "unknown"),
    ],
)
def test_classify_kinit(wn, stderr, outcome):
    assert wn.classify_kinit(wn.Result(1, stderr=stderr)) == outcome


def _kerberos(wn, monkeypatch, ticket, *, reachable=True, results=None):
    calls: list[tuple] = []
    results = list(results or [])

    def fake_run(cmd, **kwargs):
        calls.append((tuple(cmd), kwargs.get("input")))
        return results.pop(0) if results else wn.Result(0)

    monkeypatch.setattr(wn, "current_ticket", lambda: ticket)
    monkeypatch.setattr(wn, "kdc_reachable", lambda realm: reachable)
    monkeypatch.setattr(wn, "default_realm", lambda: "EXAMPLE.COM")
    monkeypatch.setattr(wn, "get_password", lambda: "pw")
    monkeypatch.setattr(wn, "keyring_sync", lambda user: 0)
    monkeypatch.setattr(wn, "run", fake_run)
    return calls


def test_valid_ticket_is_left_alone(wn, monkeypatch):
    now = time.time()
    ticket = wn.Ticket("U@EXAMPLE.COM", now + 3 * 3600, now + 20 * 3600)
    calls = _kerberos(wn, monkeypatch, ticket)
    assert wn.kerberos_refresh(auto=True) == 0
    assert calls == []


def test_ticket_close_to_expiry_is_renewed_without_password(wn, monkeypatch):
    now = time.time()
    ticket = wn.Ticket("U@EXAMPLE.COM", now + 3600, now + 20 * 3600)
    calls = _kerberos(wn, monkeypatch, ticket)
    assert wn.kerberos_refresh(auto=True) == 0
    assert calls == [(("kinit", "-R"), None)]


def test_renewal_threshold_can_be_raised_for_tests(wn, monkeypatch):
    now = time.time()
    ticket = wn.Ticket("U@EXAMPLE.COM", now + 10 * 3600, now + 20 * 3600)
    calls = _kerberos(wn, monkeypatch, ticket)
    assert wn.kerberos_refresh(auto=True) == 0 and calls == []
    monkeypatch.setenv("WORK_NET_RENEW_BEFORE_HOURS", "12")
    assert wn.kerberos_refresh(auto=True) == 0
    assert calls == [(("kinit", "-R"), None)]


def test_expired_ticket_is_requested_with_the_password(wn, monkeypatch):
    now = time.time()
    ticket = wn.Ticket("U@EXAMPLE.COM", now - 60, now + 3600)
    calls = _kerberos(wn, monkeypatch, ticket)
    assert wn.kerberos_refresh(auto=True) == 0
    assert calls == [(("kinit",), "pw\n")]


def test_no_ticket_and_kdc_unreachable_does_nothing(wn, monkeypatch):
    calls = _kerberos(wn, monkeypatch, None, reachable=False)
    assert wn.kerberos_refresh(auto=True) == 0
    assert calls == []
    assert wn.guard().describe() == "ok"


def test_hanging_kinit_is_not_counted(wn, monkeypatch):
    _kerberos(wn, monkeypatch, None, results=[wn.Result(-9, timed_out=True)])
    assert wn.kerberos_refresh(auto=True) == 1
    assert wn.guard().describe() == "ok"


def test_stopped_guard_blocks_automatic_kinit_only(wn, monkeypatch):
    calls = _kerberos(wn, monkeypatch, None)
    wn.guard().record("locked", "pw")
    assert wn.kinit_with_password(auto=True) == 0
    assert calls == []
    assert wn.kinit_with_password(auto=False) == 0
    assert calls == [(("kinit",), "pw\n")]


def test_status_names_a_stop_and_the_reset(wn, monkeypatch, capsys):
    _kerberos(wn, monkeypatch, None, reachable=False)
    wn.guard().record("expired", "secret-value")
    assert wn.status() == 0
    out = capsys.readouterr().out
    assert "stopped: the password has expired" in out and "kinit-pw" in out
    assert "secret-value" not in out


KINIT_PW = REPO / "home/core/.local/bin/kinit-pw"


def test_kinit_pw_without_terminal_obeys_the_guard(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "calls"
    stub(bin_dir, "work-net", f'echo "$@" >"{calls}"\n')
    subprocess.run(
        ["bash", str(KINIT_PW), "user@EXAMPLE.COM"],
        env={"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path)},
        stdin=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        check=True,
    )
    assert calls.read_text() == "kerberos kinit --auto -- user@EXAMPLE.COM\n"


def test_work_shell_start_requests_no_ticket(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "calls"
    for name in ("kinit", "klist", "kinit-pw", "ensure-kerberos-token", "crontab"):
        stub(bin_dir, name, f'echo {name} >>"{calls}"\n')
    subprocess.run(
        [
            "bash",
            "-c",
            '. "$1"',
            "_",
            str(REPO / "home/work/.shell/work/common/environment.sh"),
        ],
        env={
            "HOME": str(tmp_path),
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "WORK_SETUP": "true",
            "TERM": "dumb",
        },
        capture_output=True,
        check=True,
    )
    assert not calls.exists()
