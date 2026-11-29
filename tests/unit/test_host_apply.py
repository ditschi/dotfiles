"""`machine apply`: sync the host config, run Ansible, health check, revert."""

from __future__ import annotations

import os
import subprocess
import textwrap
from collections.abc import Callable
from pathlib import Path

import pytest

from host_profile_env import apply_args, load_cli, machine_env, write_host

PRIVATE_SERVER = (
    "---\ncontext: private\ndevice: server\nfeatures:\n  - zsh-full\n"
    "ssh_allow_from: []\n"
)
PRIVATE_SERVER_SHORT = (
    "---\ncontext: private\ndevice: server\nfeatures:\n  - zsh-full\n"
)


def _never(message: str) -> Callable[..., None]:
    return lambda *_a, **_k: pytest.fail(message)


def _stub_steps(
    machine, monkeypatch, ansible: Callable[..., None], health: bool | None = None
) -> None:
    """Ansible replaced by `ansible`, no tool bootstrap, optionally a fixed health check."""
    monkeypatch.setattr(machine, "run_ansible", ansible)
    monkeypatch.setattr(machine, "ensure_bootstrap_tools", lambda *_a, **_k: None)
    if health is not None:
        monkeypatch.setattr(machine, "health_check_after_apply", lambda: health)


def _repo_matches_applied(machine, repo: Path) -> None:
    (repo / "machine/hosts/testhost.yml").write_bytes(
        machine.applied_host_path.read_bytes()
    )


def _apply_exit_code(machine, args) -> object:
    with pytest.raises(SystemExit) as exc:
        machine.cmd_apply(args)
    return exc.value.code


def test_apply_syncs_then_runs_ansible(tmp_path: Path, monkeypatch):
    _cli_mod, machine, repo = machine_env(tmp_path, monkeypatch)
    write_host(
        repo,
        textwrap.dedent(
            """\
            ---
            context: private
            device: server
            features:
              - zsh-full
              - docker
            ssh_allow_from: []
            """
        ),
    )
    machine.write_profile("private", "desktop", ["zsh-full"], [])
    calls: list[str] = []

    def fake_ansible(*_a, **_k):
        calls.append("ansible")

    _stub_steps(machine, monkeypatch, fake_ansible, health=True)

    assert machine.cmd_apply(apply_args()) == 0
    assert machine.current_host() == ("private", "server")
    assert calls == ["ansible"]


def test_apply_skip_ansible_syncs_profile_without_system_provisioning(
    tmp_path: Path, monkeypatch
):
    _cli_mod, machine, repo = machine_env(tmp_path, monkeypatch)
    write_host(repo, PRIVATE_SERVER_SHORT)
    monkeypatch.setattr(
        machine,
        "ensure_bootstrap_tools",
        _never("skip must not bootstrap system tools"),
    )
    monkeypatch.setattr(machine, "run_ansible", _never("Ansible must be skipped"))

    assert machine.cmd_apply(apply_args(skip_ansible=True)) == 0
    assert machine.current_host() == ("private", "server")
    assert machine.applied_host()["ansible"] is True


def test_remote_apply_skip_ansible_does_not_connect(tmp_path: Path, monkeypatch):
    _cli_mod, machine, repo = machine_env(tmp_path, monkeypatch)
    write_host(
        repo, "---\ncontext: work\ndevice: server\nfeatures:\n  - zsh-full\n", "remote"
    )
    monkeypatch.setattr(machine, "run_ansible", _never("Ansible must be skipped"))

    assert machine.cmd_apply(apply_args(limit="remote", skip_ansible=True)) == 0


def test_apply_reverts_profile_on_ansible_failure(tmp_path: Path, monkeypatch):
    _cli_mod, machine, repo = machine_env(tmp_path, monkeypatch)
    write_host(repo, PRIVATE_SERVER)
    machine.write_profile("private", "desktop", ["zsh-full", "fonts"], [])
    calls: list[str] = []

    def flaky_ansible(*_a, **_k):
        calls.append("ansible")
        if len(calls) == 1:
            raise subprocess.CalledProcessError(1, ["ansible-playbook"])

    _stub_steps(machine, monkeypatch, flaky_ansible, health=True)

    assert _apply_exit_code(machine, apply_args()) == 1
    assert machine.current_host() == ("private", "desktop")
    assert machine.saved_features() == ["zsh-full", "fonts"]
    assert len(calls) == 2  # fail + revert re-run


def test_apply_does_not_retry_unchanged_profile_after_failure(tmp_path, monkeypatch):
    _cli_mod, machine, repo = machine_env(tmp_path, monkeypatch)
    machine.write_profile("work", "desktop", ["zsh-full"], [])
    _repo_matches_applied(machine, repo)
    original = machine.applied_host_path.read_bytes()
    calls = []

    def denied_ansible(*_args, **_kwargs):
        calls.append("ansible")
        raise subprocess.CalledProcessError(2, ["ansible-playbook"])

    _stub_steps(machine, monkeypatch, denied_ansible)
    with pytest.raises(SystemExit):
        machine.cmd_apply(apply_args())
    assert calls == ["ansible"]
    assert machine.applied_host_path.read_bytes() == original


def test_apply_authenticates_sudo_before_bootstrapping_tools(tmp_path, monkeypatch):
    _cli_mod, machine, repo = machine_env(tmp_path, monkeypatch)
    machine.write_profile("work", "desktop", ["zsh-full"], [])
    _repo_matches_applied(machine, repo)
    calls: list[str] = []
    monkeypatch.setattr(
        machine,
        "authenticate_sudo_for_ansible",
        lambda ask: calls.append(f"sudo:{ask}"),
    )
    monkeypatch.setattr(
        machine, "ensure_bootstrap_tools", lambda *_a, **_k: calls.append("tools")
    )
    monkeypatch.setattr(
        machine, "run_ansible", lambda *_a, **_k: calls.append("ansible")
    )
    monkeypatch.setattr(machine, "health_check_after_apply", lambda: True)

    assert machine.cmd_apply(apply_args(no_become=False)) == 0
    assert calls == ["sudo:True", "tools", "sudo:True", "ansible"]


def test_apply_asks_again_after_the_tool_install_without_a_recovery_run(
    tmp_path, monkeypatch
):
    """The second sudo failure is a sudo failure: restore the profile, no re-run."""
    _cli_mod, machine, repo = machine_env(tmp_path, monkeypatch)
    write_host(repo, PRIVATE_SERVER)
    machine.write_profile("private", "desktop", ["zsh-full"], [])
    asked: list[str] = []

    def sudo(_ask):
        asked.append("sudo")
        if len(asked) == 2:
            raise subprocess.CalledProcessError(1, ["sudo", "-v"], output="expired")

    monkeypatch.setattr(machine, "authenticate_sudo_for_ansible", sudo)
    _stub_steps(machine, monkeypatch, _never("Ansible must not run"))
    with pytest.raises(SystemExit):
        machine.cmd_apply(apply_args(no_become=False))
    assert asked == ["sudo", "sudo"]
    assert machine.current_host() == ("private", "desktop")


def test_apply_without_ansible_never_asks_for_sudo(tmp_path, monkeypatch):
    _cli_mod, machine, repo = machine_env(tmp_path, monkeypatch)
    machine.write_profile("work", "desktop", ["zsh-full"], [])
    _repo_matches_applied(machine, repo)
    monkeypatch.setattr(
        machine, "authenticate_sudo_for_ansible", _never("no sudo without Ansible")
    )

    assert machine.cmd_apply(apply_args(no_become=False, skip_ansible=True)) == 0


def test_apply_without_sudo_restores_the_profile_and_runs_no_ansible(
    tmp_path, monkeypatch
):
    _cli_mod, machine, repo = machine_env(tmp_path, monkeypatch)
    write_host(repo, PRIVATE_SERVER)
    machine.write_profile("private", "desktop", ["zsh-full"], [])

    def no_sudo(_ask):
        raise subprocess.CalledProcessError(1, ["sudo", "-v"], output="wrong password")

    monkeypatch.setattr(machine, "authenticate_sudo_for_ansible", no_sudo)
    monkeypatch.setattr(
        machine, "ensure_bootstrap_tools", _never("no tool install without sudo")
    )
    monkeypatch.setattr(machine, "run_ansible", _never("Ansible must not run"))
    with pytest.raises(SystemExit):
        machine.cmd_apply(apply_args(no_become=False))
    assert machine.current_host() == ("private", "desktop")


def test_apply_reverts_on_health_check_failure(tmp_path: Path, monkeypatch):
    _cli_mod, machine, repo = machine_env(tmp_path, monkeypatch)
    write_host(repo, PRIVATE_SERVER)
    machine.write_profile("private", "desktop", ["zsh-full"], [])
    revert_runs = {"n": 0}

    def counting_ansible(*_a, **_k):
        revert_runs["n"] += 1

    _stub_steps(machine, monkeypatch, counting_ansible, health=False)

    assert _apply_exit_code(machine, apply_args()) == 1
    assert machine.current_host() == ("private", "desktop")
    assert revert_runs["n"] == 2


@pytest.mark.parametrize("step", ["ansible", "health"])
def test_apply_failure_names_the_failed_step(tmp_path: Path, monkeypatch, capsys, step):
    _cli_mod, machine, repo = machine_env(tmp_path, monkeypatch)
    machine.write_profile("private", "desktop", ["zsh-full"], [])
    _repo_matches_applied(machine, repo)

    def ansible(*_a, **_k):
        if step == "ansible":
            raise subprocess.CalledProcessError(2, ["ansible-playbook"])

    _stub_steps(machine, monkeypatch, ansible)
    monkeypatch.setattr(
        machine,
        "zsh_health_failure",
        lambda: "zsh printed errors on startup: boom",
    )
    monkeypatch.setattr(machine, "dotfiles_health_failure", lambda: "")
    monkeypatch.setattr(machine, "telegraf_problem", lambda: "")
    with pytest.raises(SystemExit):
        machine.cmd_apply(apply_args())
    out = capsys.readouterr().out
    if step == "ansible":
        assert "Review Ansible's error" in out
        assert "`sudo ansible-playbook`" in out
        assert "health check failed" not in out
    else:
        assert "health check failed: zsh printed errors on startup: boom" in out
        assert "Ansible" not in out and "sudo" not in out
        assert "then run: machine apply" in out


def _health_with_missing_tool(machine, monkeypatch, still_missing: bool):
    missing = "zsh printed errors on startup: mise WARN  missing: npm:x@1"
    state = {"installed": False}
    runs = []

    def zsh():
        return missing if not state["installed"] or still_missing else ""

    def run(args, **_kwargs):
        runs.append(list(args))
        state["installed"] = True

    monkeypatch.setattr(machine, "zsh_health_failure", zsh)
    monkeypatch.setattr(machine, "dotfiles_health_failure", lambda: "")
    monkeypatch.setattr(machine, "telegraf_problem", lambda: "")
    monkeypatch.setattr(machine, "dotfiles_env", lambda: {})
    monkeypatch.setattr(load_cli().system, "run", run)
    return runs


def test_health_check_installs_missing_mise_tools_once(tmp_path, monkeypatch, capsys):
    _cli_mod, machine, _repo = machine_env(tmp_path, monkeypatch)
    runs = _health_with_missing_tool(machine, monkeypatch, still_missing=False)

    assert machine.health_check_after_apply() is True
    assert runs == [["mise", "install"]]
    assert "running mise install once" in capsys.readouterr().out


def test_health_check_names_mise_install_when_tools_stay_missing(
    tmp_path, monkeypatch, capsys
):
    _cli_mod, machine, _repo = machine_env(tmp_path, monkeypatch)
    runs = _health_with_missing_tool(machine, monkeypatch, still_missing=True)

    assert machine.health_check_after_apply() is False
    assert runs == [["mise", "install"]]
    assert "(run: mise install)" in capsys.readouterr().out


def test_health_check_does_not_install_for_other_zsh_errors(tmp_path, monkeypatch):
    _cli_mod, machine, _repo = machine_env(tmp_path, monkeypatch)
    runs = _health_with_missing_tool(machine, monkeypatch, still_missing=True)
    monkeypatch.setattr(
        machine, "zsh_health_failure", lambda: "zsh printed errors on startup: boom"
    )

    assert machine.health_check_after_apply() is False
    assert runs == []


def test_apply_remote_requires_host_file(tmp_path: Path, monkeypatch):
    _cli_mod, machine, _repo = machine_env(tmp_path, monkeypatch)
    assert _apply_exit_code(machine, apply_args(limit="missing-host")) == 1


def test_health_check_ignores_sshd_without_root(tmp_path: Path, monkeypatch):
    # As a normal user `sshd -t` fails (host keys unreadable) and `sudo -n`
    # fails without cached credentials; that must not roll back an apply.
    _cli_mod, machine, _repo = machine_env(tmp_path, monkeypatch)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("sshd", "sudo"):
        stub = bin_dir / name
        stub.write_text("#!/bin/sh\nexit 1\n")
        stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    machine.write_profile("private", "desktop", ["zsh-full", "sshd-home"], [])
    assert machine.health_check_after_apply() is True


def test_health_check_fails_when_zsh_is_unhealthy(tmp_path: Path, monkeypatch):
    _cli_mod, machine, _repo = machine_env(tmp_path, monkeypatch)
    monkeypatch.setattr(machine, "zsh_health_failure", lambda: "zsh failed to start")
    assert machine.health_check_after_apply() is False
    monkeypatch.setattr(machine, "zsh_health_failure", lambda: "")
    assert machine.health_check_after_apply() is True


def test_apply_skips_ansible_when_the_host_config_switches_it_off(
    tmp_path, monkeypatch
):
    _cli_mod, machine, repo = machine_env(tmp_path, monkeypatch)
    write_host(
        repo,
        "---\ncontext: work\ndevice: desktop\nansible: false\nfeatures:\n  - zsh-full\n",
    )
    monkeypatch.setattr(machine, "run_ansible", _never("ansible must not run"))
    assert machine.cmd_apply(apply_args()) == 0
    assert machine.applied_host()["ansible"] is False
    assert machine.system_paths_relevant(["ansible/workstation.yml"]) == []


def test_ansible_failure_names_the_switch(tmp_path, monkeypatch):
    import machine_cli.commands as commands_mod

    _cli_mod, machine, _repo = machine_env(tmp_path, monkeypatch)
    messages = []
    monkeypatch.setattr(commands_mod, "log", messages.append)

    def denied(*_a, **_k):
        raise subprocess.CalledProcessError(2, ["ansible-playbook"])

    monkeypatch.setattr(machine, "run_ansible", denied)
    with pytest.raises(subprocess.CalledProcessError):
        machine.run_ansible_or_hint("workstation", "", True, True)
    assert any("ansible: false" in m for m in messages)


def test_apply_runs_syncthing_ignores_and_a_failure_does_not_stop_it(
    tmp_path: Path, monkeypatch
):
    _cli_mod, machine, repo = machine_env(tmp_path, monkeypatch)
    write_host(
        repo, "---\ncontext: private\ndevice: desktop\nfeatures:\n  - syncthing\n"
    )
    calls: list[str] = []

    def failing_step():
        calls.append("syncthing")
        raise OSError("boom")

    monkeypatch.setattr(machine, "run_syncthing_ignores", failing_step)
    args = apply_args(skip_ansible=True)
    assert machine.cmd_apply(args) == 0
    assert calls == ["syncthing"]

    calls.clear()
    args.user_steps = False
    assert machine.cmd_apply(args) == 0
    assert calls == []
