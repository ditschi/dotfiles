"""work-net: systemd units and how `machine` enables them."""

from __future__ import annotations

import subprocess
import sys

import pytest

from package_sets import REPO


UNITS = REPO / "home/work/.config/systemd/user"


def test_kerberos_timer_runs_the_refresh_every_10_minutes():
    timer = (UNITS / "work-net-kerberos.timer").read_text()
    service = (UNITS / "work-net-kerberos.service").read_text()
    assert "OnBootSec=1min" in timer and "OnUnitActiveSec=10min" in timer
    assert "Unit=work-net-kerberos.service" in timer
    assert "ExecStart=%h/.local/bin/work-net kerberos refresh --auto" in service


@pytest.fixture
def machine(tmp_path, monkeypatch):
    from machine_loader import load_machine_module

    home = tmp_path / "home"
    (home / ".config/systemd/user").mkdir(parents=True)
    repo = tmp_path / "dotfiles"
    (repo / ".git").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("DOTFILES_REPO", str(repo))
    monkeypatch.setenv(
        "MACHINE_APPLIED_HOST_FILE", str(home / ".local/share/machine/applied.yml")
    )
    monkeypatch.setenv("MACHINE_STATE_DIR", str(home / ".local/share/machine"))
    cli = load_machine_module("machine_work_net", REPO / "machine_cli/machine")
    monkeypatch.setattr(cli.system, "in_docker", lambda: False)
    ran: list[list[str]] = []

    def fake_run(args, **kwargs):
        ran.append(list(args))
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(cli.system, "have", lambda name: True)
    monkeypatch.setattr(cli.system, "run", fake_run)
    instance = cli.Machine()
    monkeypatch.setattr(instance, "ensure_linger", lambda: None)
    instance.ran = ran
    return instance


def assert_unit_follows_the_feature(
    machine, unit: str, context: str, features: list[str], action: str
) -> None:
    """With `unit` present, `ensure_update_timer` runs `systemctl --user <action> --now`."""
    (machine.home / ".config/systemd/user" / unit).write_text("")
    machine.write_profile(context, "server", features, [])
    machine.ensure_update_timer()
    assert ["systemctl", "--user", action, "--now", unit] in machine.ran


@pytest.mark.parametrize(
    "features, action",
    [(["zsh-full", "kerberos"], "enable"), (["zsh-full"], "disable")],
)
def test_kerberos_timer_follows_the_feature(machine, features, action):
    assert_unit_follows_the_feature(
        machine, "work-net-kerberos.timer", "work", features, action
    )


def test_hosts_without_work_net_units_are_untouched(machine):
    machine.ensure_update_timer()
    assert machine.ran == []


@pytest.mark.parametrize(
    "device, tool, action",
    [
        ("desktop", True, "enable"),
        ("server", True, "disable"),
        ("desktop", False, "disable"),
    ],
)
def test_vpn_watcher_only_on_desktops_with_the_osd_tool(
    machine, monkeypatch, tmp_path, device, tool, action
):
    updates = sys.modules["machine_cli.updates"]
    osd_tool = tmp_path / "osd-vpn-connect"
    if tool:
        osd_tool.write_text("")
    monkeypatch.setattr(updates, "OSD_VPN_CONNECT", osd_tool)
    (machine.home / ".config/systemd/user/work-net-vpn-watch.service").write_text("")
    machine.write_profile("work", device, ["kerberos"], [])
    machine.ensure_update_timer()
    assert ["systemctl", "--user", action, "--now", "work-net-vpn-watch.service"] in (
        machine.ran
    )


def test_vpn_watch_unit_follows_the_graphical_session():
    unit = (UNITS / "work-net-vpn-watch.service").read_text()
    assert "PartOf=graphical-session.target" in unit
    assert "WantedBy=graphical-session.target" in unit
    assert "ExecStart=%h/.local/bin/work-net vpn watch" in unit
    assert "ExecStop" not in unit


@pytest.mark.parametrize(
    "features, action",
    [(["zsh-full", "ssh-tunnel"], "enable"), (["zsh-full"], "disable")],
)
def test_ssh_tunnel_unit_follows_the_feature(machine, features, action):
    assert_unit_follows_the_feature(
        machine, "ssh-tunnel.service", "private", features, action
    )


@pytest.mark.parametrize(
    "target, unit, device",
    [
        ("default.target", "ssh-tunnel.service", "server"),
        ("graphical-session.target", "ntfy-desktop.service", "desktop"),
    ],
)
def test_unit_left_enabled_after_its_group_is_unlinked(machine, target, unit, device):
    wants = machine.home / ".config/systemd/user" / f"{target}.wants"
    wants.mkdir()
    (wants / unit).symlink_to(f"/gone/{unit}")
    machine.write_profile("private", device, ["zsh-full"], [])
    machine.ensure_update_timer()
    assert ["systemctl", "--user", "disable", "--now", unit] in machine.ran
    assert not (wants / unit).is_symlink()


@pytest.mark.parametrize(
    "features, action",
    [(["zsh-full", "ntfy-desktop"], "enable"), (["zsh-full"], "disable")],
)
def test_ntfy_desktop_unit_follows_the_feature(machine, features, action):
    assert_unit_follows_the_feature(
        machine, "ntfy-desktop.service", "private", features, action
    )
