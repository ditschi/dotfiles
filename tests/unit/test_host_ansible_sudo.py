"""Running Ansible: a working ansible-playbook, sudo authentication, command output."""

from __future__ import annotations

import getpass
import json
import os
import subprocess
from pathlib import Path

import pytest

from host_profile_env import load_cli, machine_env


def _fake_tool(directory: Path, name: str, exit_code: int) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    tool = directory / name
    tool.write_text(f"#!/bin/sh\nexit {exit_code}\n", encoding="utf-8")
    tool.chmod(0o755)


def test_ansible_works_rejects_shim_that_cannot_run(tmp_path: Path, monkeypatch):
    """A leftover shim (e.g. pipx venv after a Python upgrade) is not a working ansible."""
    cli_mod, _machine, _repo = machine_env(tmp_path, monkeypatch)
    bin_dir = tmp_path / "bin"
    monkeypatch.setenv("PATH", str(bin_dir))

    assert not cli_mod.system.ansible_works()
    _fake_tool(bin_dir, "ansible-playbook", 1)
    assert not cli_mod.system.ansible_works()
    _fake_tool(bin_dir, "ansible-playbook", 0)
    assert cli_mod.system.ansible_works()


def test_ansible_works_rejects_shim_that_needs_the_user_site(
    tmp_path: Path, monkeypatch
):
    """Root does not see ~/.local, so a pip --user shim fails there (sudo)."""
    cli_mod, _machine, _repo = machine_env(tmp_path, monkeypatch)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    shim = bin_dir / "ansible-playbook"
    shim.write_text(
        '#!/bin/sh\n[ -n "$PYTHONNOUSERSITE" ] && exit 1\nexit 0\n', encoding="utf-8"
    )
    shim.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))

    assert not cli_mod.system.ansible_works()


def test_bootstrap_reinstalls_broken_ansible(tmp_path: Path, monkeypatch):
    cli_mod, machine, _repo = machine_env(tmp_path, monkeypatch)
    commands: list[list[str]] = []
    states = iter([False, True])

    monkeypatch.setattr(cli_mod.system, "have", lambda _name: True)
    monkeypatch.setattr(cli_mod.system, "ansible_works", lambda: next(states))
    monkeypatch.setattr(
        cli_mod.system, "run", lambda cmd, **_k: commands.append(list(cmd))
    )
    monkeypatch.setattr(machine, "ensure_uv", lambda: True)

    machine.ensure_bootstrap_tools(False, True, False)
    assert ["uv", "tool", "install", "--force", "ansible-core"] in commands


def test_run_ansible_uses_classic_sudo_for_local_runs(tmp_path: Path, monkeypatch):
    """sudo-rs prompts are not recognised by Ansible; local runs pick sudo.ws if present."""
    cli_mod, machine, repo = machine_env(tmp_path, monkeypatch)
    (repo / "ansible/workstation.yml").write_text("---\n", encoding="utf-8")
    commands: list[list[str]] = []
    monkeypatch.setattr(machine, "record_ansible_applied", lambda: None)
    monkeypatch.setattr(
        cli_mod.system, "run", lambda cmd, **_k: commands.append(list(cmd))
    )
    monkeypatch.setattr(cli_mod.system, "is_root", lambda: True)
    classic_sudo = "ansible_become_exe=sudo.ws"

    monkeypatch.setattr(cli_mod.system, "have", lambda name: name == "sudo.ws")
    machine.run_ansible("workstation", ask_become=False)
    assert classic_sudo in commands[-1]
    machine.run_ansible("workstation", limit="homeserver", ask_become=False)
    assert classic_sudo not in commands[-1]

    monkeypatch.setattr(cli_mod.system, "have", lambda _name: False)
    machine.run_ansible("workstation", ask_become=False)
    assert classic_sudo not in commands[-1]


def _sudo_env(
    tmp_path,
    monkeypatch,
    *,
    ticket=False,
    allowed=True,
    root=False,
    list_err="",
    validate_rc=0,
    validate_err="",
):
    """Local runs: `sudo -v` once in a terminal, then ansible-playbook as root."""
    cli_mod, machine, repo = machine_env(tmp_path, monkeypatch)
    (repo / "ansible/workstation.yml").write_text("---\n", encoding="utf-8")
    monkeypatch.delattr(machine, "authenticate_sudo_for_ansible")
    monkeypatch.setattr(machine, "record_ansible_applied", lambda: None)
    monkeypatch.setattr(cli_mod.system, "is_tty", lambda: True)
    monkeypatch.setattr(cli_mod.system, "is_root", lambda: root)
    monkeypatch.setattr(
        cli_mod.system, "have", lambda name: name in ("sudo", "ansible-playbook")
    )
    monkeypatch.setattr(
        cli_mod.system, "which", lambda name: f"/opt/bin/{name}", raising=False
    )
    monkeypatch.setattr(getpass, "getpass", lambda _p: pytest.fail("machine asked"))
    monkeypatch.setattr(getpass, "getuser", lambda: "alice")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/run/user/1000/bus")
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/1000")
    monkeypatch.setenv("MACHINE_HARDWARE", "laptop")
    state = {"ticket": ticket}
    seen = {"sudo": [], "ansible": [], "validate_kw": []}

    def fake_run(cmd, **kw):
        cmd = list(cmd)
        if cmd[:3] == ["sudo", "-n", "true"]:
            return subprocess.CompletedProcess(cmd, 0 if state["ticket"] else 1)
        if cmd[:2] == ["sudo", "-v"]:
            seen["sudo"].append(cmd)
            seen["validate_kw"].append(kw)
            state["ticket"] = validate_rc == 0
            return subprocess.CompletedProcess(cmd, validate_rc, "", validate_err)
        if cmd[:3] == ["sudo", "-n", "-l"]:
            seen["sudo"].append(cmd)
            return subprocess.CompletedProcess(cmd, 0 if allowed else 1, "", list_err)
        seen["ansible"].append(cmd)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(cli_mod.system, "run", fake_run)
    return cli_mod, machine, seen


def _extra_vars(cmd: list[str]) -> dict:
    merged: dict = {}
    for i, arg in enumerate(cmd):
        if arg in ("-e", "--extra-vars") and cmd[i + 1].startswith("{"):
            merged.update(json.loads(cmd[i + 1]))
    return merged


def test_local_run_authenticates_once_through_sudo(tmp_path, monkeypatch):
    _cli_mod, machine, seen = _sudo_env(tmp_path, monkeypatch)
    machine.run_ansible("workstation")
    machine.run_ansible("workstation")  # e.g. the revert run: same terminal ticket

    assert [c for c in seen["sudo"] if c[:2] == ["sudo", "-v"]] == [["sudo", "-v"]]
    cmd = seen["ansible"][-1]
    assert cmd[:4] == ["sudo", "-n", "--", "env"]
    assert "/opt/bin/ansible-playbook" in cmd
    assert "--become-password-file" not in cmd
    assert "--ask-become-pass" not in cmd


def test_local_run_uses_the_same_sudo_as_become(tmp_path, monkeypatch):
    """The sudo ticket belongs to one implementation: sudo.ws when it exists."""
    cli_mod, machine, seen = _sudo_env(tmp_path, monkeypatch)
    ran: list[list[str]] = []

    def fake_run(cmd, **_kw):
        ran.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(cli_mod.system, "run", fake_run)
    monkeypatch.setattr(
        cli_mod.system, "have", lambda name: name in ("sudo", "sudo.ws")
    )
    machine.run_ansible("workstation")
    assert ran[-1][:2] == ["sudo.ws", "-n"]
    assert "ansible_become_exe=sudo.ws" in ran[-1]
    assert all(c[0] != "sudo" for c in ran)


def _capture_notify_send(cli_mod, monkeypatch) -> list:
    """Patch system.have/run so a notify-send call is captured instead of skipped."""
    notified: list = []
    real_run = cli_mod.system.run

    def run(cmd, **kw):
        cmd = list(cmd)
        if cmd[0] == "notify-send":
            notified.append(cmd)
        return real_run(cmd, **kw)

    monkeypatch.setattr(
        cli_mod.system,
        "have",
        lambda name: name in ("sudo", "ansible-playbook", "notify-send"),
    )
    monkeypatch.setattr(cli_mod.system, "run", run)
    return notified


def test_sudo_authentication_notifies_success(tmp_path, monkeypatch):
    """A fingerprint prompt otherwise gives no feedback once the terminal scrolls on."""
    cli_mod, machine, _seen = _sudo_env(tmp_path, monkeypatch)
    notified = _capture_notify_send(cli_mod, monkeypatch)
    machine.run_ansible("workstation")
    assert notified == [
        ["notify-send", "--app-name=machine", "sudo for Ansible", "Authenticated."]
    ]


def test_sudo_authentication_notifies_failure(tmp_path, monkeypatch):
    """The log message no longer claims every machine offers a fingerprint prompt."""
    cli_mod, machine, _seen = _sudo_env(tmp_path, monkeypatch, validate_rc=1)
    notified = _capture_notify_send(cli_mod, monkeypatch)
    with pytest.raises(subprocess.CalledProcessError):
        machine.run_ansible("workstation")
    assert notified == [
        [
            "notify-send",
            "--app-name=machine",
            "sudo for Ansible",
            "Authentication failed.",
        ]
    ]


def test_ctrl_c_during_sudo_authentication_reaches_sudo_only(tmp_path, monkeypatch):
    """Ctrl+C skips the fingerprint in PAM; machine ignores it while sudo -v runs."""
    import signal

    cli_mod, machine, seen = _sudo_env(tmp_path, monkeypatch)
    handlers: list = []
    real_run = cli_mod.system.run

    def run(cmd, **kw):
        if list(cmd)[:2] == ["sudo", "-v"]:
            handlers.append(signal.getsignal(signal.SIGINT))
        return real_run(cmd, **kw)

    monkeypatch.setattr(cli_mod.system, "run", run)
    before = signal.getsignal(signal.SIGINT)
    machine.run_ansible("workstation")
    assert handlers == [signal.SIG_IGN]
    assert signal.getsignal(signal.SIGINT) is before


def test_local_run_with_a_valid_ticket_does_not_prompt(tmp_path, monkeypatch):
    _cli_mod, machine, seen = _sudo_env(tmp_path, monkeypatch, ticket=True)
    machine.run_ansible("workstation")
    assert not [c for c in seen["sudo"] if c[:2] == ["sudo", "-v"]]
    assert seen["ansible"][-1][:2] == ["sudo", "-n"]


def test_local_run_passes_login_user_and_environment(tmp_path, monkeypatch):
    _cli_mod, machine, seen = _sudo_env(tmp_path, monkeypatch)
    machine.run_ansible("workstation")
    cmd = seen["ansible"][-1]
    first, last = cmd.index("env") + 1, cmd.index("/opt/bin/ansible-playbook")
    env_args = cmd[first:last]
    assert "MACHINE_HARDWARE=laptop" in env_args
    assert "PYTHONDONTWRITEBYTECODE=1" in env_args
    home = os.environ["HOME"]
    assert (
        f"ANSIBLE_COLLECTIONS_PATH={home}/.ansible/collections"
        ":/usr/share/ansible/collections"
    ) in env_args
    extra = _extra_vars(cmd)
    assert extra["machine_login_user"] == "alice"
    assert extra["machine_runs_as_root"] is True
    assert (
        "machine_user_session_env" not in extra
    )  # no Ansible task needs the GNOME session
    assert "machine_user_path" in extra


def test_local_run_without_terminal_never_prompts(tmp_path, monkeypatch, capsys):
    """Fails like an Ansible run (CalledProcessError), so apply restores the config."""
    cli_mod, machine, seen = _sudo_env(tmp_path, monkeypatch)
    monkeypatch.setattr(cli_mod.system, "is_tty", lambda: False)
    with pytest.raises(subprocess.CalledProcessError):
        machine.run_ansible("workstation")
    assert seen["sudo"] == [] and seen["ansible"] == []
    assert "interactive `machine update`" in capsys.readouterr().err


def test_no_become_in_a_terminal_without_ticket_names_the_flag(
    tmp_path, monkeypatch, capsys
):
    _cli_mod, machine, seen = _sudo_env(tmp_path, monkeypatch)
    with pytest.raises(subprocess.CalledProcessError):
        machine.run_ansible("workstation", ask_become=False)
    assert seen["sudo"] == [] and seen["ansible"] == []
    assert "without `--no-become`" in capsys.readouterr().err


def test_ticket_gone_after_authentication_is_not_called_a_refusal(
    tmp_path, monkeypatch, capsys
):
    _cli_mod, machine, seen = _sudo_env(
        tmp_path,
        monkeypatch,
        allowed=False,
        list_err="sudo: interactive authentication is required",
    )
    with pytest.raises(subprocess.CalledProcessError):
        machine.run_ansible("workstation")
    err = capsys.readouterr().err
    assert "expired" in err and "administrator" not in err
    assert seen["ansible"] == []


def test_no_become_uses_an_existing_ticket_only(tmp_path, monkeypatch):
    _cli_mod, machine, seen = _sudo_env(tmp_path, monkeypatch, ticket=True)
    machine.run_ansible("workstation", ask_become=False)
    assert not [c for c in seen["sudo"] if c[:2] == ["sudo", "-v"]]
    assert seen["ansible"][-1][:2] == ["sudo", "-n"]


def test_local_run_as_root_needs_no_sudo(tmp_path, monkeypatch):
    _cli_mod, machine, seen = _sudo_env(tmp_path, monkeypatch, root=True)
    monkeypatch.setenv("SUDO_USER", "bob")
    machine.run_ansible("workstation")
    cmd = seen["ansible"][-1]
    assert cmd[0] == "ansible-playbook" and seen["sudo"] == []
    assert _extra_vars(cmd)["machine_login_user"] == "bob"


def test_refused_root_run_names_the_command(tmp_path, monkeypatch, capsys):
    _cli_mod, machine, seen = _sudo_env(tmp_path, monkeypatch, allowed=False)
    with pytest.raises(subprocess.CalledProcessError):
        machine.run_ansible("workstation")
    err = capsys.readouterr().err
    assert "ansible-playbook" in err and "ansible: false" in err
    assert seen["ansible"] == []


def test_sudo_step_authenticates_and_checks_permission_without_ansible(
    tmp_path, monkeypatch
):
    _cli_mod, machine, seen = _sudo_env(tmp_path, monkeypatch)
    machine.authenticate_sudo_for_ansible(True)
    assert [c[:2] for c in seen["sudo"]] == [["sudo", "-v"], ["sudo", "-n"]]
    assert seen["sudo"][1][-1] == "/opt/bin/ansible-playbook"
    assert seen["ansible"] == []
    machine.authenticate_sudo_for_ansible(True)  # ticket valid: no second prompt
    assert [c for c in seen["sudo"] if c[:2] == ["sudo", "-v"]] == [["sudo", "-v"]]


def test_sudo_step_as_root_does_nothing(tmp_path, monkeypatch):
    _cli_mod, machine, seen = _sudo_env(tmp_path, monkeypatch, root=True)
    machine.authenticate_sudo_for_ansible(True)
    assert seen["sudo"] == [] and seen["ansible"] == []


def test_sudo_step_without_terminal_never_prompts(tmp_path, monkeypatch, capsys):
    cli_mod, machine, seen = _sudo_env(tmp_path, monkeypatch)
    monkeypatch.setattr(cli_mod.system, "is_tty", lambda: False)
    with pytest.raises(subprocess.CalledProcessError):
        machine.authenticate_sudo_for_ansible(True)
    assert seen["sudo"] == []
    assert "interactive `machine update`" in capsys.readouterr().err


def test_sudo_step_keeps_the_prompt_visible(tmp_path, monkeypatch):
    """stderr is read for the cause of a failure, but sudo's messages still show."""
    _cli_mod, machine, seen = _sudo_env(tmp_path, monkeypatch)
    machine.authenticate_sudo_for_ansible(True)
    assert seen["validate_kw"][0].get("tee_stderr") is True
    assert seen["validate_kw"][0]["env"]["LC_ALL"] == "C"


@pytest.mark.parametrize(
    "stderr, expected",
    [
        ("sudo: 3 incorrect password attempts\n", "wrong password"),
        (
            "sudo: Authentication failed, try again.\n"
            "sudo: maximum 3 incorrect authentication attempts\n",
            "wrong password",
        ),
        ("Sorry, user alice may not run sudo on host.\n", "no sudo permission"),
        ("sudo: I'm sorry bob. I'm afraid I can't do that\n", "no sudo permission"),
        ("alice is not in the sudoers file.\n", "no sudo permission"),
        ("sudo: something else\n", "sudo authentication failed; system changes"),
    ],
)
def test_sudo_step_names_the_cause_of_a_failed_authentication(
    tmp_path, monkeypatch, capsys, stderr, expected
):
    _cli_mod, machine, seen = _sudo_env(
        tmp_path, monkeypatch, validate_rc=1, validate_err=stderr
    )
    with pytest.raises(subprocess.CalledProcessError) as caught:
        machine.authenticate_sudo_for_ansible(True)
    assert expected in capsys.readouterr().err
    assert expected in caught.value.output
    assert [c[:2] for c in seen["sudo"]] == [["sudo", "-v"]]  # no permission check


def test_ansible_run_after_a_failed_authentication_does_not_start(
    tmp_path, monkeypatch
):
    _cli_mod, machine, seen = _sudo_env(
        tmp_path, monkeypatch, validate_rc=1, validate_err="3 incorrect password"
    )
    with pytest.raises(subprocess.CalledProcessError):
        machine.run_ansible("workstation")
    assert seen["ansible"] == []


def test_remote_run_lets_ansible_ask_for_the_password(tmp_path, monkeypatch):
    _cli_mod, machine, seen = _sudo_env(tmp_path, monkeypatch)
    machine.run_ansible("workstation", limit="homeserver")
    cmd = seen["ansible"][-1]
    assert cmd[0] == "ansible-playbook" and "--ask-become-pass" in cmd
    assert seen["sudo"] == []


def test_log_marks_warnings_and_keeps_plain_text_when_piped(tmp_path, capsys):
    cli_mod = load_cli()
    cli_mod.log("WARNING: " + "x" * 200)
    with pytest.raises(SystemExit):
        cli_mod.die("boom")
    captured = capsys.readouterr()
    # not a terminal: no colour codes, no wrapping
    assert captured.out == "machine: WARNING: " + "x" * 200 + "\n"
    assert captured.err == "machine: boom\n"


def test_debug_shows_commands_only_when_enabled(tmp_path, monkeypatch, capsys):
    cli_mod, _machine, _repo = machine_env(tmp_path, monkeypatch)
    cli_mod.system.run(["true"])
    assert capsys.readouterr().out == ""
    cli_mod.core.set_debug(True)
    try:
        cli_mod.system.run(["true"])
    finally:
        cli_mod.core.set_debug(False)
    assert capsys.readouterr().out == "machine: $ true\n"


def test_run_can_tee_stderr_to_the_terminal_and_return_it(capfd):
    system = load_cli().system
    result = system.run(
        ["sh", "-c", "echo prompt-text >&2; exit 3"], check=False, tee_stderr=True
    )
    assert result.returncode == 3
    assert result.stderr == "prompt-text\n"
    assert "prompt-text" in capfd.readouterr().err


def test_tee_stderr_forwards_a_prompt_without_a_newline(capfd):
    system = load_cli().system
    result = system.run(
        ["sh", "-c", "printf 'Password: ' >&2; exit 0"], tee_stderr=True
    )
    assert result.stderr == "Password: "
    assert "Password: " in capfd.readouterr().err


def test_tee_stderr_honours_check_and_rejects_capture():
    system = load_cli().system
    with pytest.raises(subprocess.CalledProcessError):
        system.run(["sh", "-c", "exit 2"], tee_stderr=True)
    with pytest.raises(ValueError):
        system.run(["true"], tee_stderr=True, capture=True)


def test_tee_stderr_survives_undecodable_bytes():
    system = load_cli().system
    result = system.run(
        ["sh", "-c", "printf '\\377bad' >&2"], check=False, tee_stderr=True
    )
    assert result.stderr.endswith("bad")
