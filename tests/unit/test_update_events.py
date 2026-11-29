"""`machine update`: event log, PATH, feature table, status details."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from package_sets import REPO
from update_helpers import (
    HOST_YAML,
    git_out,
    load_cli,
    machine_system,
    push_change,
    read_events,
    run_auto_update,
    run_update,
)


FEATURE_TABLE = "ansible/group_vars/all/features.yml"


def _feature_table(*extra: str) -> str:
    rows = "".join(f"  {name}:\n    help: x\n    groups: [{name}]\n" for name in extra)
    return f"feature_table:\n  zsh-full:\n    help: Shell stack\n{rows}"


def test_update_writes_groups_of_a_feature_added_with_its_table_row(
    update_env, monkeypatch
):
    """The feature table read before the fast-forward must not hide a new feature."""
    machine, repo, other, _home, _calls = update_env
    features = sys.modules["machine_cli.features"]
    monkeypatch.setattr(features, "TABLE_PATH", repo / FEATURE_TABLE)
    push_change(other, FEATURE_TABLE, _feature_table())
    git_out("pull", "-q", cwd=repo)
    assert "headroom" not in machine.host_dotfile_groups()  # table read and cached

    (other / FEATURE_TABLE).write_text(_feature_table("headroom"))
    push_change(
        other,
        "machine/hosts/testhost.yml",
        HOST_YAML.format(context="private", device="desktop").replace(
            "  - zsh-full\n", "  - zsh-full\n  - headroom\n"
        ),
    )
    assert run_update(machine, skip_ansible=True) == 0
    assert '"headroom"' in machine.mise_local_config.read_text()


def test_auto_update_logs_applied_and_nothing_when_up_to_date(update_env):
    machine, _repo, other, _home, _calls = update_env

    assert run_auto_update(machine) == 0
    assert read_events(machine) == []  # nothing new, nothing logged

    push_change(other, "home/dot_new", "x\n")
    assert run_auto_update(machine) == 0
    (event,) = read_events(machine)
    assert (event["event"], event["outcome"]) == ("update-auto", "applied")


def test_auto_update_logs_revert_with_reason(update_env, monkeypatch):
    machine, _repo, other, _home, _calls = update_env
    push_change(other, "home/dot_new", "x\n")
    monkeypatch.setattr(machine, "zsh_health_failure", lambda: "zsh failed to start")

    assert run_auto_update(machine) == 0
    (event,) = read_events(machine)
    assert event["outcome"] == "reverted" and event["reason"] == "zsh-unhealthy"


def test_manual_update_logs_force(update_env):
    machine, _repo, other, _home, _calls = update_env
    push_change(other, "home/dot_new", "x\n")

    assert run_update(machine, force=True) == 0
    (event,) = read_events(machine)
    assert (event["event"], event["outcome"], event["reason"]) == (
        "update",
        "applied",
        "force",
    )


def test_update_warns_when_the_host_is_not_set_up(update_env, monkeypatch, capsys):
    machine, *_rest, calls = update_env
    monkeypatch.setattr(machine, "mise_local_config", machine.repo / "missing.toml")

    assert run_update(machine) == 0
    assert "dotfiles" not in calls
    assert "bootstrap" in capsys.readouterr().out
    assert machine.read_update_state()["state"] == "attention"


def test_user_bin_is_added_to_path_without_a_login_shell(tmp_path, monkeypatch):
    system = machine_system()
    user_bin = tmp_path / ".local/bin"
    user_bin.mkdir(parents=True)
    (user_bin / "mise").write_text("#!/bin/sh\n")
    (user_bin / "mise").chmod(0o755)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    assert not system.have("mise")

    system.ensure_user_bin_on_path(tmp_path)
    system.ensure_user_bin_on_path(tmp_path)
    assert os.environ["PATH"] == f"{user_bin}:/usr/bin:/bin"
    assert system.have("mise")


def test_mise_shims_are_added_to_path_without_a_login_shell(tmp_path, monkeypatch):
    system = machine_system()
    shims = tmp_path / ".local/share/mise/shims"
    shims.mkdir(parents=True)
    (shims / "bw").write_text("#!/bin/sh\n")
    (shims / "bw").chmod(0o755)
    user_bin = tmp_path / ".local/bin"
    monkeypatch.setenv("PATH", f"/usr/bin:{user_bin}:/bin")

    system.ensure_user_bin_on_path(tmp_path)
    system.ensure_user_bin_on_path(tmp_path)
    assert os.environ["PATH"] == f"{shims}:/usr/bin:{user_bin}:/bin"
    assert system.have("bw")


def test_cli_puts_user_bin_on_path_before_running_a_command():
    entry = (REPO / "machine_cli/machine").read_text()
    _head, main = entry.split('if __name__ == "__main__":')
    assert main.index("ensure_user_bin_on_path") < main.index("app(")


@pytest.mark.parametrize("answer, ran", [("", True), ("n", False)], ids=["yes", "no"])
def test_update_offers_bootstrap_in_a_terminal(update_env, monkeypatch, answer, ran):
    machine, *_rest, _calls = update_env
    cli = load_cli()
    monkeypatch.setattr(machine, "mise_local_config", machine.repo / "missing.toml")
    monkeypatch.setattr(cli.system, "is_tty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt: answer)
    runs = []
    real_run = cli.system.run

    def fake_run(args, **kwargs):
        if str(args[0]).endswith("/bootstrap"):
            runs.append(list(args))
            return None
        return real_run(args, **kwargs)

    monkeypatch.setattr(cli.system, "run", fake_run)

    run_update(machine)

    assert (runs == [[str(machine.repo / "bootstrap")]]) is ran


FEATURE_TABLE = """\
feature_table:
  gnome:
    help: {help}
    groups: {groups}
    server: {server}
"""


def _push_feature_table(other: Path, help="GNOME", groups="[]", server="excluded"):
    push_change(
        other,
        "ansible/group_vars/all/features.yml",
        FEATURE_TABLE.format(help=help, groups=groups, server=server),
    )


def test_feature_table_change_for_the_cli_only_needs_no_system_step(update_env):
    machine, repo, other, _home, calls = update_env
    _push_feature_table(other)
    assert run_update(machine) == 0 and calls[-1] == "apply"
    machine.record_ansible_applied()
    calls.clear()

    _push_feature_table(other, help="GNOME and extensions", groups="[gnome]")
    assert "system" not in machine.update_plan(fetch=True)["steps"]
    assert run_update(machine) == 0
    assert "apply" not in calls


def test_feature_table_change_for_ansible_needs_the_system_step(update_env):
    machine, repo, other, _home, calls = update_env
    _push_feature_table(other)
    assert run_update(machine) == 0
    machine.record_ansible_applied()

    _push_feature_table(other, server="optional")
    assert "system" in machine.update_plan(fetch=True)["steps"]


def test_auto_update_applies_a_cli_only_feature_table_change(update_env):
    machine, repo, other, _home, _calls = update_env
    _push_feature_table(other)
    assert run_update(machine) == 0
    machine.record_ansible_applied()

    _push_feature_table(other, help="new help")
    assert run_auto_update(machine) == 0
    assert machine.read_update_state()["state"] == "updated"


def test_update_logs_the_number_of_kept_local_changes(update_env, capsys):
    machine, repo, other, _home, _calls = update_env
    push_change(other, "home/dot_new", "x\n")
    (repo / "wip-a.txt").write_text("a\n")
    (repo / "wip-b.txt").write_text("b\n")

    assert run_update(machine) == 0
    out = capsys.readouterr().out
    assert "keeping 2 local changes (machine status -v lists them)" in out
    assert "wip-a.txt" not in out


def test_write_dotfile_groups_reports_a_changed_list(update_env, monkeypatch):
    machine, *_ = update_env
    machine.write_dotfile_groups()
    assert machine.write_dotfile_groups() is False
    monkeypatch.setattr(machine, "host_dotfile_groups", lambda: ["core", "gnome"])
    assert machine.write_dotfile_groups() is True
    assert "gnome" in machine.mise_local_config.read_text()


def test_fetching_records_the_time_of_the_check(update_env, monkeypatch, tmp_path):
    machine, *_ = update_env
    stamp = tmp_path / "last-check"
    monkeypatch.setattr(machine, "update_last_check", stamp)

    machine.update_plan(fetch=False)
    assert not stamp.exists()
    machine.update_plan(fetch=True)
    assert stamp.read_text().startswith("20")


def test_status_shows_a_low_disk(update_env, capsys, tmp_path, monkeypatch):
    machine, *_ = update_env
    assert machine.cmd_status() == 0
    assert "free space: machine attention" not in capsys.readouterr().out

    info = tmp_path / "mountinfo"
    info.write_text(
        "20 1 253:1 / /mnt/data rw,relatime shared:1 - ext4 /dev/vdb rw\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("MACHINE_MOUNTINFO", str(info))
    gib = 1024**3
    stat = os.statvfs_result(
        (
            4096,
            4096,
            500 * gib // 4096,
            12 * gib // 4096,
            12 * gib // 4096,
            0,
            0,
            0,
            0,
            255,
        )
    )
    monkeypatch.setattr(type(machine), "statvfs", staticmethod(lambda _p: stat))
    assert machine.cmd_status() == 0
    out = capsys.readouterr().out
    assert "⚠ /mnt/data 98% full → free space: machine attention" in out
    assert "\x1b[" not in out
