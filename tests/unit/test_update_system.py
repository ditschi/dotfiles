"""`machine update`: the system step, sudo, linger and failing steps."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path

import pytest

from package_sets import REPO
from update_helpers import (
    HOST_YAML,
    git_out,
    load_cli,
    machine_system,
    make_conflict,
    push_change,
    run_auto_update,
    run_update,
)


def _failing_ansible_env(machine, monkeypatch, calls):
    monkeypatch.delattr(
        machine, "cmd_apply"
    )  # use the real apply, not the fixture stub

    def ansible(*_a, **_k):
        calls.append("ansible")
        if len(calls) == 1:
            raise subprocess.CalledProcessError(1, ["ansible-playbook"])

    monkeypatch.setattr(machine, "run_ansible", ansible)
    monkeypatch.setattr(machine, "ensure_bootstrap_tools", lambda *_a, **_k: None)


def _assert_server_profile_is_restored(
    machine, other: Path, ansible_calls: list[str]
) -> None:
    """A pushed device change fails the update; the desktop profile comes back."""
    push_change(
        other,
        "machine/hosts/testhost.yml",
        HOST_YAML.format(context="private", device="server"),
    )

    assert run_update(machine) == 1
    assert "ansible apply" in machine.read_update_state()["reason"]
    assert "device: desktop" in machine.applied_host_path.read_text()
    assert ansible_calls == ["ansible", "ansible"]  # failed apply + revert run


def test_update_restores_profile_when_ansible_fails(update_env, monkeypatch):
    machine, _repo, other, _home, _calls = update_env
    ansible_calls: list[str] = []
    _failing_ansible_env(machine, monkeypatch, ansible_calls)
    _assert_server_profile_is_restored(machine, other, ansible_calls)


def test_update_restores_profile_when_health_check_fails(update_env, monkeypatch):
    machine, _repo, other, _home, _calls = update_env
    ansible_calls: list[str] = []
    monkeypatch.delattr(machine, "cmd_apply")
    monkeypatch.setattr(
        machine, "run_ansible", lambda *_a, **_k: ansible_calls.append("ansible")
    )
    monkeypatch.setattr(machine, "ensure_bootstrap_tools", lambda *_a, **_k: None)
    monkeypatch.setattr(machine, "health_check_after_apply", lambda: False)
    _assert_server_profile_is_restored(machine, other, ansible_calls)


def test_update_keeps_unchanged_profile_when_ansible_fails(update_env, monkeypatch):
    machine, _repo, _other, _home, _calls = update_env
    ansible_calls: list[str] = []
    _failing_ansible_env(machine, monkeypatch, ansible_calls)
    before = machine.applied_host_path.read_bytes()

    assert run_update(machine, system=True) == 1
    assert machine.applied_host_path.read_bytes() == before
    assert ansible_calls == ["ansible"]  # not retried


def _fake_loginctl(directory: Path, linger: str) -> Path:
    log = directory / "loginctl.log"
    directory.mkdir(parents=True, exist_ok=True)
    tool = directory / "loginctl"
    tool.write_text(
        "#!/bin/sh\n"
        f'echo "$@" >> "{log}"\n'
        f'[ "$1" = show-user ] && echo {linger}\n'
        "exit 0\n"
    )
    tool.chmod(0o755)
    return log


def _linger_machine(update_env, tmp_path, monkeypatch, linger: str):
    machine, *_ = update_env
    log = _fake_loginctl(tmp_path / "bin", linger)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    monkeypatch.setattr(
        machine.ensure_linger.__func__.__globals__["system"], "in_docker", lambda: False
    )
    return machine, log


def test_ensure_linger_enables_it_when_off(update_env, tmp_path, monkeypatch):
    machine, log = _linger_machine(update_env, tmp_path, monkeypatch, "no")
    machine.ensure_linger()
    assert "enable-linger" in log.read_text()


def test_ensure_linger_leaves_enabled_linger_alone(update_env, tmp_path, monkeypatch):
    machine, log = _linger_machine(update_env, tmp_path, monkeypatch, "yes")
    machine.ensure_linger()
    assert "enable-linger" not in log.read_text()


def test_ensure_linger_is_skipped_without_loginctl(update_env, tmp_path, monkeypatch):
    machine, *_ = update_env
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    machine.ensure_linger()  # must not raise


def test_update_system_flag_applies_without_profile_change(update_env):
    machine, _repo, _other, _home, calls = update_env
    assert run_update(machine, system=True) == 0
    assert calls[-1] == "apply"


def test_update_skip_ansible_keeps_system_change_pending(update_env, capsys):
    machine, _repo, other, _home, calls = update_env
    push_change(other, "ansible/roles/x.yml", "x\n")

    assert run_update(machine, skip_ansible=True) == 0
    assert calls == ["env", "dotfiles", "tools"]
    assert "system changes remain pending" in capsys.readouterr().out
    assert "ansible/roles/x.yml" in machine.pending_system_paths("HEAD")


def test_update_skip_ansible_overrides_system_flag(update_env):
    machine, _repo, other, _home, calls = update_env
    push_change(other, "ansible/roles/x.yml", "x\n")

    assert run_update(machine, system=True, skip_ansible=True) == 0
    assert calls == ["env", "dotfiles", "tools"]
    assert "ansible/roles/x.yml" in machine.pending_system_paths("HEAD")


def _recording_sudo(machine, monkeypatch, calls, error=None):
    def sudo(ask_become):
        calls.append(f"sudo:{ask_become}")
        if error:
            raise error

    monkeypatch.setattr(machine, "authenticate_sudo_for_ansible", sudo)


def test_update_authenticates_sudo_before_the_slow_steps(update_env, monkeypatch):
    machine, _repo, other, _home, calls = update_env
    _recording_sudo(machine, monkeypatch, calls)
    push_change(other, "ansible/roles/x.yml", "x\n")

    assert run_update(machine) == 0
    assert calls == ["sudo:True", "env", "dotfiles", "tools", "apply"]


def test_update_with_the_system_flag_authenticates_first(update_env, monkeypatch):
    machine, _repo, _other, _home, calls = update_env
    _recording_sudo(machine, monkeypatch, calls)

    assert run_update(machine, system=True) == 0
    assert calls[0] == "sudo:True" and calls[-1] == "apply"


def test_home_only_update_never_asks_for_sudo(update_env, monkeypatch):
    machine, _repo, other, _home, calls = update_env
    _recording_sudo(machine, monkeypatch, calls)
    push_change(other, "home/dot_new", "x\n")

    assert run_update(machine) == 0
    assert calls == ["env", "dotfiles", "tools"]


def test_update_without_ansible_never_asks_for_sudo(update_env, monkeypatch):
    machine, _repo, _other, _home, calls = update_env
    _recording_sudo(machine, monkeypatch, calls)
    assert run_update(machine, system=True, skip_ansible=True) == 0
    monkeypatch.setattr(machine, "saved_ansible", lambda: False)
    assert run_update(machine, system=True) == 0
    assert not [c for c in calls if c.startswith("sudo")]


def test_auto_update_never_asks_for_sudo(update_env, monkeypatch):
    machine, _repo, other, _home, calls = update_env
    _recording_sudo(machine, monkeypatch, calls)
    push_change(other, "ansible/roles/x.yml", "x\n")

    assert run_auto_update(machine) == 0
    assert calls == []


def test_update_without_sudo_still_runs_the_steps_that_need_no_root(
    update_env, monkeypatch, capsys
):
    machine, _repo, _other, _home, calls = update_env
    error = subprocess.CalledProcessError(
        1, ["sudo", "-v"], output="sudo authentication failed: wrong password"
    )
    _recording_sudo(machine, monkeypatch, calls, error)

    assert run_update(machine, system=True) == 1
    assert calls == ["sudo:True", "env", "dotfiles", "tools"]  # no apply
    assert "wrong password" in capsys.readouterr().out
    reason = machine.read_update_state()["reason"]
    assert "ansible apply" in reason


def test_update_without_sudo_restores_a_changed_host_config(update_env, monkeypatch):
    machine, repo, other, _home, calls = update_env
    error = subprocess.CalledProcessError(1, ["sudo", "-v"], output="no permission")
    _recording_sudo(machine, monkeypatch, calls, error)
    seen: list[tuple] = []
    monkeypatch.setattr(
        machine, "run_dotfiles_apply", lambda: seen.append(machine.current_host())
    )
    push_change(
        other,
        "machine/hosts/testhost.yml",
        HOST_YAML.format(context="private", device="server"),
    )

    assert run_update(machine) == 1
    # the steps that need no root ran with the new host config; then it was restored
    assert seen == [("private", "server")]
    assert "device: desktop" in machine.applied_host_path.read_text()
    assert "apply" not in calls

    # the next update finds the host config changed again and applies it
    monkeypatch.setattr(machine, "authenticate_sudo_for_ansible", lambda _ask: None)
    calls.clear()
    assert run_update(machine) == 0
    assert calls[-1] == "apply"


def test_update_survives_an_oserror_at_the_sudo_check(update_env, monkeypatch, capsys):
    machine, _repo, _other, _home, calls = update_env
    _recording_sudo(machine, monkeypatch, calls, OSError("sudo vanished"))

    assert run_update(machine, system=True) == 1
    assert calls == ["sudo:True", "env", "dotfiles", "tools"]
    assert "ansible apply failed: sudo vanished" in capsys.readouterr().out


def test_update_reports_zsh_failure_without_reloading(update_env, monkeypatch):
    machine, _repo, other, _home, _calls = update_env
    push_change(other, "home/dot_placeholder", "changed\n")
    monkeypatch.setattr(machine, "zsh_health_failure", lambda: "zsh: parse error")

    assert run_update(machine) == 1
    state = machine.read_update_state()
    assert state["state"] == "attention" and "zsh" in state["reason"]
    details = machine.update_failure_file.read_text()
    assert details.startswith("zsh health check failed")
    assert details.endswith("zsh: parse error\n")


def _failing(calls: list[str], name: str):
    def run(*_a, **_k):
        calls.append(name)
        raise subprocess.CalledProcessError(1, [name])

    return run


def _system_update_with_failing(update_env, monkeypatch, attr: str, name: str):
    """`machine update --system` with the step `attr` failing; it must end with 1."""
    machine, _repo, _other, _home, calls = update_env
    monkeypatch.setattr(machine, attr, _failing(calls, name))

    assert run_update(machine, system=True) == 1
    return machine, calls


def test_update_env_failure_still_applies_everything(update_env, monkeypatch):
    machine, calls = _system_update_with_failing(
        update_env, monkeypatch, "cmd_env_pull", "env"
    )
    assert calls == ["env", "dotfiles", "tools", "apply"]
    state = machine.read_update_state()
    assert state["state"] == "attention" and "env pull" in state["reason"]
    assert "env pull failed" in machine.update_failure_file.read_text()


def test_update_dotfile_failure_skips_tools_and_zsh_check(update_env, monkeypatch):
    machine, _repo, other, _home, calls = update_env
    push_change(other, "home/dot_placeholder", "changed\n")
    monkeypatch.setattr(machine, "run_dotfiles_apply", _failing(calls, "dotfiles"))
    monkeypatch.setattr(
        machine, "zsh_health_failure", lambda: calls.append("zsh") or ""
    )

    assert run_update(machine, system=True) == 1
    assert calls == ["env", "dotfiles", "apply"]
    details = machine.update_failure_file.read_text()
    assert "tool install skipped: needs dotfile apply" in details
    assert "zsh health check skipped: needs dotfile apply" in details


def test_update_tool_failure_still_runs_ansible(update_env, monkeypatch):
    machine, calls = _system_update_with_failing(
        update_env, monkeypatch, "run_tools_install", "tools"
    )
    assert calls == ["env", "dotfiles", "tools", "apply"]
    assert "tool install" in machine.read_update_state()["reason"]


def test_update_names_every_failed_step(update_env, monkeypatch):
    machine, _repo, _other, _home, calls = update_env
    monkeypatch.setattr(machine, "cmd_env_pull", _failing(calls, "env"))

    def apply_fails(_args):
        calls.append("apply")
        machine_cli_core().die("apply aborted")

    monkeypatch.setattr(machine, "cmd_apply", apply_fails)

    assert run_update(machine, system=True) == 1
    reason = machine.read_update_state()["reason"]
    assert "env pull" in reason and "ansible apply" in reason
    assert "ansible apply failed: apply aborted" in (
        machine.update_failure_file.read_text()
    )


def test_update_without_mise_still_pulls_env(update_env, monkeypatch):
    machine, _repo, _other, _home, calls = update_env
    monkeypatch.setattr(
        machine_system(), "have", lambda name: name != "mise" and name != "zsh"
    )

    assert run_update(machine) == 0
    assert calls == ["env"]
    assert "not set up" in machine.read_update_state()["reason"]


def test_update_ctrl_c_stops_at_once(update_env, monkeypatch):
    machine, _repo, _other, _home, calls = update_env

    def interrupted():
        calls.append("dotfiles")
        raise KeyboardInterrupt

    monkeypatch.setattr(machine, "run_dotfiles_apply", interrupted)

    with pytest.raises(KeyboardInterrupt):
        run_update(machine, system=True)
    assert calls == ["env", "dotfiles"]


def machine_cli_core():
    import machine_cli.core as core_module

    return core_module


def test_attention_shows_failed_check_output(update_env, capsys, monkeypatch):
    machine, *_ = update_env
    machine.state_dir.mkdir(parents=True, exist_ok=True)
    machine.update_failure_file.write_text("zsh: parse error\n")
    machine.write_update_state("attention", "reverted", failed_revision="abc")
    monkeypatch.setattr(machine_system(), "is_tty", lambda: True)
    monkeypatch.setattr(machine_system(), "prompt_yes_no", lambda *a, **k: False)

    assert machine.cmd_attention() == 0
    assert "zsh: parse error" in capsys.readouterr().out


def test_attention_conflict_item_runs_update_without_a_yes_no_question(
    update_env, monkeypatch
):
    machine, repo, other, _home, _calls = update_env
    make_conflict(repo, other)
    git_out("fetch", "-q", cwd=repo)
    (item,) = machine.attention_items()
    assert item.kind == "update" and item.question is None
    assert "conflict with local changes" in item.text


def test_update_content_change_runs_only_the_converge_check(update_env):
    machine, _repo, other, _home, calls = update_env
    push_change(other, "home/dot_placeholder", "changed\n")

    assert run_update(machine) == 0
    assert calls == ["env", "dotfiles", "tools"]


def test_update_converges_when_nothing_is_incoming(update_env):
    machine, *_rest, calls = update_env

    assert run_update(machine) == 0
    assert calls == ["env", "dotfiles", "tools"]


def test_update_reports_no_system_change_for_a_host_without_ansible_runs(update_env):
    machine, _repo, other, _home, calls = update_env
    machine.write_update_state("none", ansible_applied_rev="")
    push_change(other, "ansible/roles/x.yml", "x\n")

    assert machine.update_plan(fetch=True)["steps"] == []
    assert run_update(machine) == 0
    assert "apply" not in calls


def test_update_ignores_docs_and_dump_files_for_the_system_step(update_env):
    machine, _repo, other, _home, calls = update_env
    push_change(other, "ansible/README.md", "x\n")
    push_change(other, "ansible/dump_packages.yml", "x\n")
    push_change(other, "ansible/inventory/hosts.yml", "x\n")

    assert machine.update_plan(fetch=True)["steps"] == []
    assert run_update(machine) == 0
    assert "apply" not in calls


def test_update_runs_system_step_when_ansible_changed(update_env):
    machine, _repo, other, _home, calls = update_env
    push_change(other, "ansible/roles/x.yml", "x\n")

    assert run_update(machine) == 0
    assert calls == ["env", "dotfiles", "tools", "apply"]


def test_update_check_changes_nothing(update_env, capsys):
    machine, repo, other, _home, calls = update_env
    push_change(other, "home/dot_new", "x\n")
    head = git_out("rev-parse", "HEAD", cwd=repo)

    assert (
        machine.cmd_update(
            argparse.Namespace(force=False, system=False, check=True, json=True)
        )
        == 0
    )
    plan = json.loads(capsys.readouterr().out)
    assert plan["steps"] == ["dotfiles", "shell"] and plan["blockers"] == []
    assert git_out("rev-parse", "HEAD", cwd=repo) == head
    assert calls == []


def test_update_refuses_second_update_while_locked(update_env, capsys):
    import fcntl

    machine, _repo, _other, _home, _calls = update_env
    machine.state_dir.mkdir(parents=True, exist_ok=True)
    with open(machine.state_dir / "update.lock", "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        with pytest.raises(SystemExit):
            run_update(machine)
    assert "already running" in capsys.readouterr().err


def test_classify_incoming_paths():
    load_cli()  # puts machine_cli on sys.path
    from machine_cli.local_changes import classify_paths as classify

    assert classify([("M", "home/core/.zshrc")]) == ["shell"]
    assert classify([("A", "home/core/.new")]) == ["dotfiles", "shell"]
    assert classify([("M", "home/core/.shell/zsh/init.zsh")]) == ["shell"]
    assert classify([("A", "home/core/.shell/common/environment.sh")]) == [
        "dotfiles",
        "shell",
    ]
    assert classify([("D", "home/work/.shell/work/zsh/ldap-helpers.zsh")]) == [
        "dotfiles",
        "shell",
    ]
    assert classify([("M", "home/core/.config/mise/mise.lock")]) == ["tools"]
    assert classify([("M", "machine_cli/machine")]) == []
    assert classify([("A", "machine_cli/updates.py")]) == []
    assert classify([("M", "ansible/site.yml"), ("M", "machine/hosts/h.yml")]) == [
        "host-config",
        "system",
    ]
    assert classify([("M", "docs/x.md")]) == []


def test_commit_stages_the_docs_and_agent_instructions(tmp_path, monkeypatch):
    from test_bw_and_answers import isolated_machine

    cli, machine = isolated_machine(tmp_path, monkeypatch)
    monkeypatch.setattr(machine, "move_git_overrides", lambda interactive: None)
    ran = []
    monkeypatch.setattr(cli.system, "run", lambda cmd, **kw: ran.append(cmd))

    assert machine.cmd_commit(argparse.Namespace(message="docs")) == 0

    git, _c, _repo, add, *staged = next(cmd for cmd in ran if "add" in cmd)
    assert (git, add) == ("git", "add")
    assert {"docs", "Readme.md", "openspec", "AGENTS.md", "CLAUDE.md"} <= set(staged)
    assert all((REPO / path).exists() for path in staged)


def test_update_runs_syncthing_ignores_after_the_tools(update_env, monkeypatch):
    machine, _repo, other, _home, calls = update_env
    monkeypatch.setattr(
        machine, "run_syncthing_ignores", lambda: calls.append("syncthing")
    )
    seen = []
    monkeypatch.setattr(
        machine,
        "cmd_apply",
        lambda args: seen.append(args) or calls.append("apply") or 0,
    )
    push_change(other, "ansible/roles/x.yml", "x\n")

    assert run_update(machine) == 0
    assert calls == ["env", "dotfiles", "tools", "syncthing", "apply"]
    # apply must not run the step a second time
    assert seen[0].user_steps is False


def test_update_syncthing_failure_still_runs_ansible(update_env, monkeypatch):
    machine, _repo, other, _home, calls = update_env

    def fail():
        calls.append("syncthing")
        raise OSError("boom")

    monkeypatch.setattr(machine, "run_syncthing_ignores", fail)
    push_change(other, "ansible/roles/x.yml", "x\n")

    assert run_update(machine) == 1
    assert calls == ["env", "dotfiles", "tools", "syncthing", "apply"]


def test_update_runs_niri_config_after_ansible(update_env, monkeypatch):
    machine, _repo, other, _home, calls = update_env
    monkeypatch.setattr(machine, "run_syncthing_ignores", lambda: None)
    monkeypatch.setattr(machine, "run_niri_config", lambda: calls.append("niri"))
    push_change(other, "ansible/roles/x.yml", "x\n")

    assert run_update(machine) == 0
    assert calls == ["env", "dotfiles", "tools", "apply", "niri"]


def test_manual_update_syncs_technical_user_passwords_before_env_pull(
    update_env, monkeypatch
):
    machine, _repo, _other, _home, calls = update_env
    monkeypatch.setattr(
        machine, "sync_techuser_passwords", lambda **_: calls.append("techuser") or 0
    )

    assert run_update(machine) == 0
    assert calls.index("techuser") < calls.index("env")


def test_failing_technical_user_sync_does_not_fail_the_update(update_env, monkeypatch):
    machine, _repo, _other, _home, _calls = update_env

    def boom(**_):
        raise SystemExit("bw exploded")

    monkeypatch.setattr(machine, "sync_techuser_passwords", boom)

    assert run_update(machine) == 0


def test_background_update_does_not_sync_technical_user_passwords(
    update_env, monkeypatch
):
    machine, _repo, _other, _home, _calls = update_env
    monkeypatch.setattr(
        machine,
        "sync_techuser_passwords",
        lambda *a, **k: pytest.fail("the background update must not sync"),
    )

    run_auto_update(machine)
