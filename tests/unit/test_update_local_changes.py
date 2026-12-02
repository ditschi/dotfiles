"""`machine update` with local changes: conflicts, stash, rebase, .bashrc."""

from __future__ import annotations

from pathlib import Path

import pytest

from update_helpers import (
    commit_local,
    git_out,
    load_cli,
    machine_system,
    make_conflict,
    push_change,
    run_update,
)


def test_update_stops_on_conflict_without_a_terminal(update_env, capsys):
    machine, repo, other, _home, calls = update_env
    make_conflict(repo, other)
    head = machine.repo_revision()

    with pytest.raises(SystemExit):
        run_update(machine)
    err = capsys.readouterr().err.strip().splitlines()
    assert (
        "1 incoming commit conflict with local changes in home/dot_placeholder"
        in err[-1]
    )
    assert (repo / "home/dot_placeholder").read_text() == "local\n"
    assert machine.repo_revision() == head and calls == []
    state = machine.read_update_state()
    assert state["state"] == "attention" and state["pending"] == "1"


def _update_on_a_terminal_stops_at_the_default(machine, monkeypatch) -> None:
    """On a terminal the conflict question defaults to resolving manually."""
    monkeypatch.setattr(machine_system(), "is_tty", lambda: True)
    asked = []
    monkeypatch.setattr(
        machine_system(),
        "choose",
        lambda title, choices, default: asked.append(choices) or default,
    )

    with pytest.raises(SystemExit):
        run_update(machine)
    assert asked and asked[0][0] == "resolve manually"


def test_update_conflict_defaults_to_manual_on_a_terminal(
    update_env, capsys, monkeypatch
):
    machine, repo, other, _home, calls = update_env
    make_conflict(repo, other)
    _update_on_a_terminal_stops_at_the_default(machine, monkeypatch)
    assert "git mergetool" in capsys.readouterr().out
    assert (repo / "home/dot_placeholder").read_text() == "local\n"
    assert calls == []


def test_update_conflict_stash_choice_updates_and_lists_the_entry(
    update_env, capsys, monkeypatch
):
    machine, repo, other, _home, _calls = update_env
    make_conflict(repo, other)
    monkeypatch.setattr(machine_system(), "is_tty", lambda: True)
    monkeypatch.setattr(
        machine_system(), "choose", lambda title, choices, default: choices[1]
    )

    assert run_update(machine) == 0
    assert (repo / "home/dot_placeholder").read_text() == "remote\n"
    entries = machine.stash_entries()
    assert len(entries) == 1 and "conflicting with origin/main" in entries[0][2]
    monkeypatch.setattr(machine_system(), "is_tty", lambda: False)
    items = machine.attention_items()
    assert [item.kind for item in items] == ["stash"]


def test_update_keeps_cleanly_merging_overlap(update_env):
    machine, repo, other, _home, _calls = update_env
    push_change(other, "home/dot_lines", "a\nb\nc\nd\ne\n")
    git_out("pull", "-q", "--ff-only", cwd=repo)
    push_change(other, "home/dot_lines", "A\nb\nc\nd\ne\n")
    (repo / "home/dot_lines").write_text("a\nb\nc\nd\nE\n")

    plan = machine.update_plan(fetch=True)
    assert plan["merged"] == ["home/dot_lines"] and plan["blockers"] == []
    assert run_update(machine) == 0
    assert (repo / "home/dot_lines").read_text() == "A\nb\nc\nd\nE\n"
    assert not git_out("stash", "list", cwd=repo).strip()


def test_plan_counts_untracked_file_at_an_added_path_as_conflict(update_env):
    machine, repo, other, _home, _calls = update_env
    push_change(other, "home/dot_new", "remote\n")
    (repo / "home/dot_new").write_text("mine\n")

    plan = machine.update_plan(fetch=True)
    assert plan["conflicts"] == ["home/dot_new"]


def test_update_keeps_unrelated_local_change(update_env):
    machine, repo, other, _home, _calls = update_env
    push_change(other, "home/dot_new", "x\n")
    (repo / "local-edit.txt").write_text("wip\n")

    assert run_update(machine) == 0
    assert (repo / "home/dot_new").is_file()
    assert (repo / "local-edit.txt").read_text() == "wip\n"


def test_update_force_stashes_only_the_conflict(update_env):
    machine, repo, other, _home, _calls = update_env
    push_change(other, "home/dot_lines", "a\nb\nc\nd\ne\n")
    git_out("pull", "-q", "--ff-only", cwd=repo)
    push_change(other, "home/dot_lines", "A\nb\nc\nd\ne\n")
    make_conflict(repo, other)
    (repo / "home/dot_lines").write_text("a\nb\nc\nd\nE\n")

    assert run_update(machine, force=True) == 0
    assert (repo / "home/dot_placeholder").read_text() == "remote\n"
    assert (repo / "home/dot_lines").read_text() == "A\nb\nc\nd\nE\n"
    entries = machine.stash_entries()
    assert len(entries) == 1
    shown = git_out("stash", "show", "--name-only", entries[0][1], cwd=repo)
    assert shown.split() == ["home/dot_placeholder"]


def test_stash_item_restores_or_keeps_the_entry(update_env, capsys, monkeypatch):
    machine, repo, other, _home, _calls = update_env
    make_conflict(repo, other)
    assert run_update(machine, force=True) == 0
    (item,) = machine.stash_items()
    assert item.question is None  # the item asks restore / drop / keep itself
    monkeypatch.setattr(
        machine_system(), "choose", lambda title, choices, default: choices[0]
    )

    assert item.resolve() == 1  # conflicts with the new upstream text
    assert machine.stash_entries()  # kept
    assert "git stash drop" in capsys.readouterr().out
    git_out("reset", "-q", "--hard", cwd=repo)
    git_out("stash", "drop", "-q", cwd=repo)
    assert machine.stash_entries() == []  # dropped by hand: the record is cleared
    assert machine.read_update_state()["stash"] == ""


def test_stash_item_keeps_by_default_and_drops_on_request(update_env, monkeypatch):
    machine, repo, other, _home, _calls = update_env
    make_conflict(repo, other)
    assert run_update(machine, force=True) == 0
    (item,) = machine.stash_items()

    assert item.resolve() == 0  # not a terminal: the default keeps it
    assert machine.stash_entries()
    monkeypatch.setattr(
        machine_system(), "choose", lambda title, choices, default: choices[1]
    )
    assert item.resolve() == 0
    assert machine.stash_entries() == []
    assert (repo / "home/dot_placeholder").read_text() == "remote\n"


def test_status_counts_stash_entries_recognised_by_name(update_env, capsys):
    machine, repo, _other, _home, _calls = update_env
    (repo / "home/dot_placeholder").write_text("aside\n")
    git_out(
        "stash", "push", "-q", "-m", "machine update 2026-01-01T00:00:00: old", cwd=repo
    )
    (repo / "home/dot_placeholder").write_text("other\n")
    git_out("stash", "push", "-q", "-m", "my own stash", cwd=repo)
    assert machine.read_update_state()["stash"] == ""  # not recorded

    entries = machine.stash_entries()
    assert [message.partition(": ")[2] for _r, _s, message in entries] == [
        "machine update 2026-01-01T00:00:00: old"
    ]
    assert machine.cmd_status() == 0
    out = capsys.readouterr().out
    assert "1 stash entry put aside by machine" in out
    assert "machine attention" in out
    assert machine.cmd_status(verbose=True) == 0
    assert "machine update 2026-01-01T00:00:00: old" in capsys.readouterr().out


def test_update_rebases_clean_diverged_history(update_env):
    machine, repo, other, _home, calls = update_env
    push_change(other, "home/dot_remote", "r\n")
    commit_local(repo, "home/dot_local", "l\n")
    (repo / "home/dot_placeholder").write_text("wip\n")

    assert run_update(machine) == 0
    assert git_out("rev-list", "--count", "origin/main..HEAD", cwd=repo).strip() == "1"
    assert git_out("rev-list", "--count", "HEAD..origin/main", cwd=repo).strip() == "0"
    assert (repo / "home/dot_remote").is_file()
    assert (repo / "home/dot_placeholder").read_text() == "wip\n"
    assert not git_out("stash", "list", cwd=repo).strip()


def _diverged_with_conflict(repo: Path, other: Path) -> None:
    """One local commit to rebase, an uncommitted change that conflicts, one that does not."""
    commit_local(repo, "home/dot_local", "l\n")
    make_conflict(repo, other)
    (repo / "home/dot_local").write_text("wip\n")


def test_diverged_plan_lists_conflicting_uncommitted_files(update_env):
    machine, repo, other, _home, _calls = update_env
    _diverged_with_conflict(repo, other)

    plan = machine.update_plan(fetch=True)
    assert plan["state"] == "diverged"
    assert plan["conflicts"] == ["home/dot_placeholder"]


def test_diverged_conflict_reason_names_files_without_a_terminal(update_env, capsys):
    machine, repo, other, _home, calls = update_env
    _diverged_with_conflict(repo, other)
    head = machine.repo_revision()

    with pytest.raises(SystemExit):
        run_update(machine)
    err = capsys.readouterr().err.strip().splitlines()
    assert "home/dot_placeholder" in err[-1]
    assert "commit, stash or discard them, then run: machine update" in err[-1]
    assert "git pull --rebase" not in err[-1]
    assert machine.repo_revision() == head and calls == []
    assert machine.read_update_state()["state"] == "attention"


@pytest.mark.parametrize("how", ["choice", "force"])
def test_diverged_conflict_stash_rebases_and_keeps_other_changes(
    update_env, monkeypatch, how
):
    machine, repo, other, _home, _calls = update_env
    _diverged_with_conflict(repo, other)
    if how == "choice":
        monkeypatch.setattr(machine_system(), "is_tty", lambda: True)
        monkeypatch.setattr(
            machine_system(), "choose", lambda title, choices, default: choices[1]
        )

    assert run_update(machine, force=how == "force") == 0
    assert git_out("rev-list", "--count", "HEAD..origin/main", cwd=repo).strip() == "0"
    assert git_out("rev-list", "--count", "origin/main..HEAD", cwd=repo).strip() == "1"
    assert (repo / "home/dot_placeholder").read_text() == "remote\n"
    assert (repo / "home/dot_local").read_text() == "wip\n"
    [entry] = machine.stash_entries()
    shown = git_out("stash", "show", "--name-only", entry[1], cwd=repo)
    assert shown.split() == ["home/dot_placeholder"]
    assert machine.stash_items()


def test_diverged_conflict_defaults_to_manual_on_a_terminal(
    update_env, capsys, monkeypatch
):
    machine, repo, other, _home, calls = update_env
    _diverged_with_conflict(repo, other)
    head = machine.repo_revision()
    _update_on_a_terminal_stops_at_the_default(machine, monkeypatch)
    assert "git rebase origin/main" in capsys.readouterr().out
    assert machine.repo_revision() == head and calls == []
    assert (repo / "home/dot_placeholder").read_text() == "local\n"
    assert machine.read_update_state()["state"] == "attention"


def test_update_does_not_rebase_a_pushed_local_commit(update_env, capsys):
    machine, repo, other, _home, calls = update_env
    push_change(other, "home/dot_remote", "r\n")
    commit_local(repo, "home/dot_local", "l\n")
    git_out("push", "-q", "origin", "HEAD:feature", cwd=repo)
    git_out("fetch", "-q", cwd=repo)

    with pytest.raises(SystemExit):
        run_update(machine)
    assert "already on a remote branch" in capsys.readouterr().err
    assert calls == []


def test_update_does_not_rebase_with_signing_on(update_env, capsys):
    machine, repo, other, _home, calls = update_env
    push_change(other, "home/dot_remote", "r\n")
    commit_local(repo, "home/dot_local", "l\n")
    git_out("config", "commit.gpgsign", "true", cwd=repo)

    with pytest.raises(SystemExit):
        run_update(machine)
    assert "commit signing is on" in capsys.readouterr().err


def test_update_does_not_rebase_merge_commits(update_env, capsys):
    machine, repo, other, _home, calls = update_env
    push_change(other, "home/dot_remote", "r\n")
    git_out("checkout", "-q", "-b", "side", cwd=repo)
    commit_local(repo, "home/dot_side", "s\n")
    git_out("checkout", "-q", "main", cwd=repo)
    commit_local(repo, "home/dot_local", "l\n")
    git_out("merge", "-q", "--no-ff", "-m", "merge side", "side", cwd=repo)

    with pytest.raises(SystemExit):
        run_update(machine)
    assert "merge commit" in capsys.readouterr().err


BLOCK = (
    "## <!-- BEGIN ANSIBLE MANAGED BLOCK - colors -->\n"
    "export X=1\n"
    "## <!-- END ANSIBLE MANAGED BLOCK - colors -->\n"
)


@pytest.fixture
def overrides(tmp_path):
    load_cli()
    from machine_cli import local_overrides

    shared = tmp_path / "repo/dot_bashrc"
    shared.parent.mkdir()
    git_out("init", "-q", cwd=shared.parent)
    shared.write_text("echo base\n")
    git_out("add", "-A", cwd=shared.parent)
    git_out(
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@t",
        "commit",
        "-q",
        "-m",
        "x",
        cwd=shared.parent,
    )
    return local_overrides, shared, tmp_path / "bashrc-local", tmp_path / "backup"


def test_new_text_moves_only_when_selected(overrides):
    lo, shared, local, backup = overrides
    shared.write_text("echo base\n" + BLOCK)
    assert lo.relocate_text(lo.OverrideFiles(shared, local, backup)).moved == []
    assert shared.read_text().endswith(BLOCK) and not local.exists()
    report = lo.relocate_text(
        lo.OverrideFiles(shared, local, backup), select=lambda chunks: chunks
    )
    assert len(report.moved) == 1
    assert shared.read_text() == "echo base\n"
    assert BLOCK in local.read_text() and "machine-local begin:" in local.read_text()
    assert list(backup.iterdir())


def test_bashrc_override_selection_shows_full_colored_diff(
    update_env, monkeypatch, capfd
):
    machine, repo, _other, _home, _calls = update_env
    shared = repo / "home/core/.bashrc"
    shared.parent.mkdir(parents=True, exist_ok=True)
    shared.write_text("echo old\n")
    git_out("add", "-A", cwd=repo)
    git_out("commit", "-q", "-m", "bashrc", cwd=repo)
    shared.write_text("echo new\n" + BLOCK)

    system = machine_system()
    monkeypatch.setattr(
        system, "choose_many", lambda _title, choices, _selected: list(choices)
    )

    machine.move_bashrc_overrides(interactive=True)

    output = capfd.readouterr().out
    assert "\x1b[31m-" in output and "\x1b[32m+" in output
    plain_output = system.click.unstyle(output)
    assert "-echo old" in plain_output
    assert "+echo new" in plain_output
    assert "+## <!-- BEGIN ANSIBLE MANAGED BLOCK - colors -->" in plain_output


def test_known_text_is_removed_silently_and_conflict_is_kept(overrides):
    lo, shared, local, backup = overrides
    shared.write_text("echo base\n" + BLOCK)
    lo.relocate_text(
        lo.OverrideFiles(shared, local, backup), select=lambda chunks: chunks
    )
    shared.write_text("echo base\n" + BLOCK)
    assert lo.text_pending(shared, local)
    report = lo.relocate_text(lo.OverrideFiles(shared, local, backup))
    assert report.removed and shared.read_text() == "echo base\n"

    changed = BLOCK.replace("X=1", "X=2")
    shared.write_text("echo base\n" + changed)
    report = lo.relocate_text(lo.OverrideFiles(shared, local, backup))
    assert report.conflicts and changed in shared.read_text()
    assert "X=1" in local.read_text()
    lo.relocate_text(
        lo.OverrideFiles(shared, local, backup), resolve=lambda *a: "shared"
    )
    assert "X=2" in local.read_text() and shared.read_text() == "echo base\n"


def test_update_removes_known_bashrc_text_without_asking(update_env):
    machine, repo, other, home, _calls = update_env
    (repo / "home/core").mkdir(parents=True, exist_ok=True)
    bashrc = repo / "home/core/.bashrc"
    bashrc.write_text("echo base\n")
    git_out("add", "-A", cwd=repo)
    git_out("commit", "-q", "-m", "bashrc", cwd=repo)
    git_out("push", "-q", "origin", "HEAD:main", cwd=repo)
    git_out("pull", "-q", cwd=other)
    (home / ".bashrc-local").write_text(
        "# machine-local begin: ## <!-- BEGIN ANSIBLE MANAGED BLOCK - colors -->\n"
        + BLOCK
        + "# machine-local end: ## <!-- BEGIN ANSIBLE MANAGED BLOCK - colors -->\n"
    )
    bashrc.write_text("echo base\n" + BLOCK)
    push_change(other, "home/dot_new", "x\n")

    assert run_update(machine) == 0
    assert bashrc.read_text() == "echo base\n"
    assert (repo / "home/dot_new").is_file()
