"""`machine update` and the automatic update: pull, apply, status."""

from __future__ import annotations

import os
import shutil

import pytest

from package_sets import REPO
from update_helpers import (
    HOST_YAML,
    commit_local,
    git_out,
    machine_system,
    push_change,
    run_auto_update,
    run_update,
)


def test_feature_units_are_switched_after_dotfiles_and_apply(update_env, monkeypatch):
    """A feature added by this update links its unit only during the update."""
    machine, repo, other, home, calls = update_env
    monkeypatch.setattr(machine, "ensure_update_timer", lambda: calls.append("timer"))
    push_change(
        other,
        "machine/hosts/testhost.yml",
        HOST_YAML.format(context="private", device="server"),
    )
    machine.set_pending(True)

    assert run_update(machine) == 0
    assert calls[-1] == "timer"
    assert calls.index("dotfiles") < len(calls) - 1
    assert calls.index("apply") < len(calls) - 1


def test_update_pulls_and_skips_apply_when_profile_unchanged(update_env):
    machine, repo, other, home, calls = update_env
    push_change(other, "home/dot_new", "x\n")
    machine.set_pending(True)

    assert run_update(machine) == 0
    assert (repo / "home/dot_new").is_file()
    assert "env" in calls and "apply" not in calls
    assert not machine.read_update_state()["pending"]


def test_update_writes_updated_state_with_new_revision(update_env):
    machine, repo, other, home, _calls = update_env
    push_change(other, "home/dot_new", "x\n")
    machine.write_update_state("available")

    assert run_update(machine) == 0
    state = machine.read_update_state()
    assert state["state"] == "updated"
    assert state["revision"] == machine.repo_revision() != ""


def test_update_blocked_by_conflicting_divergence_writes_attention_state(update_env):
    machine, repo, other, home, _calls = update_env
    push_change(other, "home/dot_placeholder", "remote\n")
    commit_local(repo, "home/dot_placeholder", "local\n")

    with pytest.raises(SystemExit):
        run_update(machine)
    state = machine.read_update_state()
    assert state["state"] == "attention" and state["pending"] == "1"
    assert "diverged: 1 local and 1 incoming commit" in state["reason"]
    assert "git pull --rebase" in state["reason"]


def test_status_is_compact_and_names_the_blocker(update_env, capsys):
    machine, repo, other, _home, _calls = update_env
    push_change(other, "home/dot_placeholder", "remote\n")
    git_out("fetch", "-q", cwd=repo)
    (repo / "home/dot_placeholder").write_text("local\n")
    machine.write_update_state("attention", "old reason")

    assert machine.cmd_status() == 0
    out = capsys.readouterr().out
    assert f"{repo} · main · 1 behind origin/main" in out
    assert "conflict with local changes in home/dot_placeholder" in out
    assert "then run: machine" in out
    assert "zsh-full" in out and "config in sync" in out
    assert "context:" not in out  # the host config is not dumped
    assert "\x1b[" not in out  # no colors when not a terminal
    assert "update pending" not in out


def test_status_verbose_shows_configs_and_files(update_env, capsys):
    machine, repo, _other, _home, _calls = update_env
    (repo / "wip.txt").write_text("x\n")

    assert machine.cmd_status(verbose=True) == 0
    out = capsys.readouterr().out
    assert "context: private" in out
    assert "local changes" in out and "wip.txt" in out


def test_status_shortens_a_checkout_in_home(update_env, monkeypatch, capsys):
    machine, repo, _other, _home, _calls = update_env
    monkeypatch.setenv("HOME", str(repo.parent))
    assert machine.cmd_status() == 0
    assert f"~/{repo.name} · main · " in capsys.readouterr().out


def test_status_notes_a_symlinked_home(update_env, monkeypatch, capsys):
    machine, _repo, _other, home, _calls = update_env
    alias = home.parent / "home-alias"
    alias.symlink_to(home)
    monkeypatch.setenv("HOME", str(alias))
    assert machine.cmd_status() == 0
    assert f"home is {home.resolve()}" in capsys.readouterr().out

    monkeypatch.setenv("HOME", str(home.resolve()))
    assert machine.cmd_status() == 0
    assert "home is" not in capsys.readouterr().out


def test_auto_update_health_check_uses_relocated_helper(update_env, monkeypatch):
    machine, _repo, _other, home, _calls = update_env
    shell_root = home / ".shell"
    (shell_root / "bash").mkdir(parents=True)
    (shell_root / "zsh").mkdir()
    shutil.copy(
        REPO / "home/core/.shell/bash/zsh-health.bash",
        shell_root / "bash/zsh-health.bash",
    )
    (home / ".zshrc").write_text("")
    (shell_root / "zsh/init.zsh").write_text("")
    antidote = home / ".local/share/antidote/mattmc3/antidote"
    antidote.mkdir(parents=True)
    (home / ".cache/zsh").mkdir(parents=True)
    (home / ".cache/zsh/plugins.zsh").write_text("# generated\n")
    bin_dir = home / "bin"
    bin_dir.mkdir()
    zsh = bin_dir / "zsh"
    zsh.write_text("#!/bin/sh\nexit 3\n")
    zsh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")

    assert "zsh failed to start (exit 3)" in machine.zsh_health_failure()


def test_attention_says_so_when_nothing_is_open(update_env, capsys):
    machine, *_ = update_env

    assert machine.cmd_attention() == 0
    assert "Nothing needs attention" in capsys.readouterr().out


def test_attention_lists_items_without_prompting_when_not_interactive(
    update_env, capsys, monkeypatch
):
    machine, repo, other, _home, calls = update_env
    machine.write_update_state("attention", "the automatic update was reverted")
    push_change(other, "ansible/new.yml", "x\n")
    git_out("fetch", "-q", cwd=repo)
    git_out("merge", "-q", "--ff-only", "origin/main", cwd=repo)
    monkeypatch.setattr(
        machine_system(), "prompt_yes_no", lambda *a, **k: pytest.fail("prompted")
    )

    assert machine.cmd_attention() == 0
    out = capsys.readouterr().out
    assert "[update] the automatic update was reverted" in out
    # no `machine apply` on the old checkout while the update item is open
    assert "the pending system step runs with the update" in out
    assert "[system]" not in out
    assert calls == []


def test_attention_offers_apply_for_a_system_update_alone(update_env, capsys):
    machine, repo, other, _home, _calls = update_env
    push_change(other, "ansible/new.yml", "x\n")
    git_out("fetch", "-q", cwd=repo)
    git_out("merge", "-q", "--ff-only", "origin/main", cwd=repo)

    assert machine.cmd_attention() == 0
    assert "[system] system update pending: ansible/new.yml" in capsys.readouterr().out


def test_attention_resolves_items_on_a_terminal(update_env, capsys, monkeypatch):
    machine, *_ = update_env
    machine.write_update_state("attention", "needs a look")
    ran = []
    monkeypatch.setattr(machine, "cmd_update", lambda args: ran.append("update") or 0)
    monkeypatch.setattr(machine_system(), "is_tty", lambda: True)
    monkeypatch.setattr(machine_system(), "prompt_yes_no", lambda *a, **k: True)

    assert machine.cmd_attention() == 0
    assert ran == ["update"]


def test_auto_update_applies_home_only_changes(update_env):
    machine, repo, other, home, calls = update_env
    push_change(other, "home/dot_new", "x\n")
    machine.set_pending(True)

    assert run_auto_update(machine) == 0
    assert (repo / "home/dot_new").is_file()
    assert calls == ["dotfiles"]
    assert machine.read_update_state()["state"] == "updated"
    assert not machine.read_update_state()["pending"]


def test_auto_update_leaves_system_change_pending(update_env):
    machine, repo, other, _home, calls = update_env
    push_change(other, "ansible/new.yml", "x\n")

    assert run_auto_update(machine) == 0
    assert not (repo / "ansible/new.yml").exists()
    assert calls == []
    assert machine.read_update_state()["state"] == "available"
    assert machine.read_update_state()["pending"] == "1"


def test_auto_update_stops_before_first_system_commit(update_env):
    machine, repo, other, _home, calls = update_env
    push_change(other, "home/dot_first", "1\n")
    push_change(other, "ansible/new.yml", "x\n")
    push_change(other, "home/dot_last", "2\n")

    assert run_auto_update(machine) == 0
    assert (repo / "home/dot_first").is_file()
    assert not (repo / "ansible/new.yml").exists()
    assert not (repo / "home/dot_last").exists()
    assert calls == ["dotfiles"]
    assert machine.read_update_state()["state"] == "available"


def test_auto_update_treats_own_host_profile_as_system_change(update_env):
    machine, repo, other, _home, _calls = update_env
    push_change(
        other,
        "machine/hosts/testhost.yml",
        HOST_YAML.format(context="private", device="server"),
    )
    assert run_auto_update(machine) == 0
    assert machine.read_update_state()["state"] == "available"
    # another host's profile does not block the automatic update
    push_change(
        other,
        "machine/hosts/other.yml",
        HOST_YAML.format(context="private", device="server"),
    )
    assert machine.safe_update_target("origin/main") is None


def test_auto_update_keeps_unrelated_local_changes(update_env):
    machine, repo, other, _home, calls = update_env
    push_change(other, "home/dot_new", "x\n")
    (repo / "home/dot_placeholder").write_text("edited\n")

    assert run_auto_update(machine) == 0
    assert (repo / "home/dot_new").is_file()
    assert (repo / "home/dot_placeholder").read_text() == "edited\n"
    assert machine.read_update_state()["state"] == "updated"
    assert not git_out("stash", "list", cwd=repo).strip()


def test_auto_update_merges_cleanly_overlapping_local_change(update_env):
    machine, repo, other, _home, _calls = update_env
    push_change(other, "home/dot_lines", "a\nb\nc\nd\ne\n")
    git_out("pull", "-q", "--ff-only", cwd=repo)
    push_change(other, "home/dot_lines", "A\nb\nc\nd\ne\n")
    (repo / "home/dot_lines").write_text("a\nb\nc\nd\nE\n")

    assert run_auto_update(machine) == 0
    assert (repo / "home/dot_lines").read_text() == "A\nb\nc\nd\nE\n"
    assert (
        machine.repo_revision() == git_out("rev-parse", "origin/main", cwd=repo).strip()
    )
    assert not git_out("stash", "list", cwd=repo).strip()


def test_auto_update_records_conflict_without_stashing(update_env):
    machine, repo, other, _home, calls = update_env
    push_change(other, "home/dot_placeholder", "remote\n")
    (repo / "home/dot_placeholder").write_text("local\n")

    assert run_auto_update(machine) == 0
    assert (repo / "home/dot_placeholder").read_text() == "local\n"
    assert calls == []
    state = machine.read_update_state()
    assert state["state"] == "attention"
    assert "conflict with local changes in home/dot_placeholder" in state["reason"]
    assert not git_out("stash", "list", cwd=repo).strip()


def test_auto_update_revert_restores_local_changes(update_env, monkeypatch):
    machine, repo, other, _home, _calls = update_env
    before = machine.repo_revision()
    push_change(other, "home/dot_new", "x\n")
    (repo / "home/dot_placeholder").write_text("edited\n")
    monkeypatch.setattr(machine, "zsh_health_failure", lambda: "zsh failed\ndetails")

    assert run_auto_update(machine) == 0
    assert machine.repo_revision() == before
    assert (repo / "home/dot_placeholder").read_text() == "edited\n"
    assert not git_out("stash", "list", cwd=repo).strip()
    assert machine.update_failure_file.read_text() == "zsh failed\ndetails\n"


def test_auto_update_does_not_rebase_diverged_history(update_env):
    machine, repo, other, _home, calls = update_env
    push_change(other, "home/dot_new", "x\n")
    commit_local(repo, "home/dot_mine", "y\n")
    head = machine.repo_revision()

    assert run_auto_update(machine) == 0
    assert calls == [] and machine.repo_revision() == head
    state = machine.read_update_state()
    assert state["state"] == "attention"
    assert "rebase cleanly → run: machine update" in state["reason"]


def _assert_auto_update_reverts(machine, before: str, reason: str) -> None:
    """The automatic update ends well but stays at `before` and asks for attention."""
    assert run_auto_update(machine) == 0
    assert machine.repo_revision() == before
    state = machine.read_update_state()
    assert state["state"] == "attention" and reason in state["reason"]


def test_auto_update_reverts_when_zsh_breaks(update_env, monkeypatch):
    machine, repo, other, _home, _calls = update_env
    before = machine.repo_revision()
    push_change(other, "home/dot_new", "x\n")
    monkeypatch.setattr(machine, "zsh_health_failure", lambda: "zsh failed to start")

    _assert_auto_update_reverts(machine, before, "reverted")

    # the broken revision is not retried until the owner runs `machine update`
    monkeypatch.setattr(machine, "zsh_health_failure", lambda: "")
    assert run_auto_update(machine) == 0
    assert machine.repo_revision() == before
    assert run_update(machine) == 0
    assert (repo / "home/dot_new").is_file()


def test_auto_update_reverts_when_dotfile_apply_fails(update_env, monkeypatch):
    machine, _repo, other, _home, _calls = update_env
    before = machine.repo_revision()
    push_change(other, "home/dot_added", "x\n")  # a new file needs a dotfile apply
    monkeypatch.setattr(machine, "_dotfiles_apply_quiet", lambda: False)

    _assert_auto_update_reverts(machine, before, "dotfile apply failed")


def test_auto_update_reverts_when_tool_install_fails(update_env, monkeypatch):
    machine, repo, other, _home, _calls = update_env
    before = machine.repo_revision()
    push_change(other, "home/core/.config/mise/mise.lock", "x\n")
    monkeypatch.setattr(machine, "_tools_install_quiet", lambda: False)

    _assert_auto_update_reverts(machine, before, "tool install failed")

    # not retried; a manual update succeeds and clears the failure
    monkeypatch.setattr(machine, "_tools_install_quiet", lambda: True)
    assert run_auto_update(machine) == 0 and machine.repo_revision() == before
    assert run_update(machine) == 0
    assert (repo / "home/core/.config/mise/mise.lock").is_file()
    assert not machine.read_update_state()["failed_revision"]


def test_auto_update_runs_tool_install_for_a_changed_lockfile(update_env, monkeypatch):
    machine, _repo, other, _home, calls = update_env
    push_change(other, "home/core/.config/mise/mise.lock", "x\n")
    monkeypatch.setattr(
        machine, "_tools_install_quiet", lambda: calls.append("tools") or True
    )

    assert run_auto_update(machine) == 0
    assert calls == ["tools"]


def test_auto_update_skips_when_another_update_runs(update_env):
    machine, repo, other, _home, calls = update_env
    push_change(other, "home/dot_new", "x\n")
    with machine.update_lock():
        assert run_auto_update(machine) == 0
    assert calls == []


def test_update_applies_when_host_profile_changed_upstream(update_env):
    machine, _repo, other, _home, calls = update_env
    push_change(
        other,
        "machine/hosts/testhost.yml",
        HOST_YAML.format(context="private", device="server"),
    )

    assert run_update(machine) == 0
    assert "device: server" in machine.applied_host_path.read_text()
    # new local group config from the synced profile is applied before ansible, after the env pull
    assert calls == ["env", "dotfiles", "tools", "apply"]
