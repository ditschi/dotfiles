from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from host_profile_env import MACHINE, home_env, load_cli, machine_env
from package_sets import REPO


def test_format_and_fingerprint_roundtrip(tmp_path: Path):
    cli = load_cli()
    text = cli.format_profile_yaml(
        cli.HostConfig(
            "private",
            "server",
            ["zsh-full", "docker", "monitoring"],
            ["laptop1", "laptop2"],
        )
    )
    path = tmp_path / "h.yml"
    path.write_text(text, encoding="utf-8")
    data = cli.parse_profile_file(path)
    assert (data["context"], data["device"]) == ("private", "server")
    assert data["ansible"] is True
    assert data["features"] == ["zsh-full", "docker", "monitoring"]
    assert data["ssh_allow_from"] == ["laptop1", "laptop2"]
    assert cli.profile_fingerprint(path)


def test_sync_host_config_from_repo(tmp_path: Path, monkeypatch):
    cli_mod = load_cli()
    repo, _home = home_env(tmp_path, monkeypatch)
    hosts = repo / "machine" / "hosts"
    hosts.mkdir(parents=True)
    host_file = hosts / "testhost.yml"
    host_file.write_text(
        textwrap.dedent(
            """\
            ---
            context: private
            device: server
            features:
              - zsh-full
              - docker
            ssh_allow_from:
              - laptop1
            """
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(cli_mod.system, "hostname_short", lambda: "testhost")

    machine = cli_mod.Machine()
    assert machine.sync_host_config_from_repo() is True
    assert machine.current_host() == ("private", "server")
    assert machine.saved_features() == ["zsh-full", "docker"]
    assert machine.saved_ssh_allow_from() == ["laptop1"]
    assert machine.sync_host_config_from_repo() is False


def test_save_host_config_to_repo(tmp_path: Path, monkeypatch):
    cli_mod = load_cli()
    repo, _home = home_env(tmp_path, monkeypatch)
    monkeypatch.setattr(cli_mod.system, "hostname_short", lambda: "box1")

    machine = cli_mod.Machine()
    path = machine.save_host_config_to_repo(
        cli_mod.HostConfig("private", "server", ["zsh-full", "monitoring"], ["laptop1"])
    )
    assert path == repo / "machine/hosts/box1.yml"
    assert "monitoring" in path.read_text(encoding="utf-8")


def test_backup_and_restore_profile(tmp_path: Path, monkeypatch):
    cli_mod = load_cli()
    repo, _home = home_env(tmp_path, monkeypatch)

    machine = cli_mod.Machine()
    machine.write_profile("private", "desktop", ["zsh-full"], [])
    bak = machine.backup_applied_host()
    assert bak and bak.is_file()
    machine.write_profile("private", "server", ["zsh-full", "docker"], ["x"])
    assert machine.current_host() == ("private", "server")
    machine.restore_applied_host(bak)
    assert machine.current_host() == ("private", "desktop")


def test_help_lists_apply_and_profile_but_no_migration():
    import subprocess

    result = subprocess.run(
        [sys.executable, str(MACHINE), "--help"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert "apply" in result.stdout
    assert "host" in result.stdout
    assert "profile" not in result.stdout
    assert "migrate" not in result.stdout
    assert "rollback" not in result.stdout


def test_repo_host_yamls_are_valid():
    cli = load_cli()
    files = sorted(
        [*(REPO / "machine/hosts").glob("*.yml"), *(REPO / "tests/hosts").glob("*.yml")]
    )
    assert files, "expected machine/hosts/*.yml"
    # CI fixtures live in tests/hosts, apart from the real hosts
    assert not list((REPO / "machine/hosts").glob("ci-*.yml"))
    for path in files:
        assert "profile:" not in path.read_text(), path.name
        data = cli.parse_profile_file(path)
        assert data["device"] in cli.DEVICES, path.name
        assert data["context"] in [*cli.CONTEXTS, ""], path.name
        feats = data.get("features") or []
        assert isinstance(feats, list)
        for feat in feats:
            assert feat in cli.FEATURES, f"{path.name}: unknown feature {feat}"
        allow = data.get("ssh_allow_from") or []
        assert isinstance(allow, list)


def test_package_table_only_names_known_features():
    from package_sets import load_group_vars

    unknown = set(load_group_vars()["packages_by_feature"]) - set(load_cli().FEATURES)
    assert not unknown, f"packages_by_feature has unknown features: {unknown}"


def test_ssh_allow_from_offers_hosts_with_a_repo_key(tmp_path, monkeypatch):
    cli_mod, machine, repo = machine_env(tmp_path, monkeypatch)
    keys = repo / "machine" / "ssh_keys"
    keys.mkdir(parents=True)
    for host in (
        "homeserver",
        "testhost",
        "homelab-ci",
    ):  # testhost is this machine; homelab-ci the CI key
        (keys / f"{host}.pub").write_text("ssh-ed25519 AAAA\n", encoding="utf-8")
    # A device's tunnel key never becomes a login on the fleet.
    tunnel_keys = repo / "machine" / "ssh_tunnel_keys"
    tunnel_keys.mkdir()
    (tunnel_keys / "offsite-nas.pub").write_text("ssh-ed25519 AAAA\n", encoding="utf-8")
    monkeypatch.setattr(
        cli_mod.system, "run", lambda *_a, **_k: pytest.fail("no Bitwarden lookup")
    )

    assert machine.known_ssh_hosts("private") == {"homeserver": ""}
    # repo keys belong to the home fleet only
    assert machine.known_ssh_hosts("work") == {}


def test_old_local_profile_is_taken_over_once(tmp_path: Path, monkeypatch):
    cli_mod, _machine, _ = machine_env(tmp_path, monkeypatch)
    legacy = tmp_path / "home/.config/machine/profile.yml"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("profile: home-server\nfeatures:\n  - zsh-full\n")
    monkeypatch.delenv("MACHINE_APPLIED_HOST_FILE")
    machine = cli_mod.Machine()
    assert not legacy.exists()
    assert machine.applied_host_path.name == "applied-host.yml"
    assert machine.current_host() == ("private", "server")
    assert "profile:" not in machine.applied_host_path.read_text()
    assert machine.saved_features() == ["zsh-full"]


def test_unknown_device_falls_back_to_the_default(tmp_path: Path, monkeypatch):
    cli_mod, machine, _ = machine_env(tmp_path, monkeypatch)
    machine.ensure_dirs()
    machine.applied_host_path.write_text("device: bogus\n")
    monkeypatch.setattr(cli_mod.system, "in_docker", lambda: False)
    monkeypatch.setattr(cli_mod.system, "boots_graphical", lambda: False)
    monkeypatch.delenv("MACHINE_DEVICE", raising=False)
    assert machine.current_device() == "server"


def test_default_context_and_device(tmp_path: Path, monkeypatch):
    import machine_cli.profile as profile_mod

    cli_mod, machine, _ = machine_env(tmp_path, monkeypatch)
    for name in ("MACHINE_CONTEXT", "MACHINE_DEVICE", "SUDO_USER"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(cli_mod.system, "in_docker", lambda: False)
    monkeypatch.setattr(cli_mod.system, "boots_graphical", lambda: True)
    monkeypatch.setattr(profile_mod.getpass, "getuser", lambda: "abc1de")
    assert (machine.default_context(), machine.default_device()) == ("work", "desktop")
    monkeypatch.setattr(profile_mod.getpass, "getuser", lambda: "ditschi")
    monkeypatch.setattr(cli_mod.system, "boots_graphical", lambda: False)
    assert (machine.default_context(), machine.default_device()) == (
        "private",
        "server",
    )

    monkeypatch.setattr(cli_mod.system, "in_docker", lambda: True)
    monkeypatch.delenv("MACHINE_CONTEXT_OVERRIDE", raising=False)
    monkeypatch.delenv("MACHINE_DEVICE_OVERRIDE", raising=False)
    assert (machine.default_context(), machine.default_device()) == ("", "container")
    monkeypatch.setenv("MACHINE_CONTEXT_OVERRIDE", "work")
    monkeypatch.setenv("MACHINE_DEVICE_OVERRIDE", "desktop")
    assert (machine.default_context(), machine.default_device()) == ("work", "desktop")


def test_excluded_features_are_reported_and_kept_out(tmp_path, monkeypatch):
    import machine_cli.profile as profile_mod

    _cli_mod, machine, _ = machine_env(tmp_path, monkeypatch)
    warnings = []
    monkeypatch.setattr(profile_mod, "warn", warnings.append)
    kept = machine.allowed_features(
        ["zsh-full", "monitoring", "starship"], "work", "desktop"
    )
    assert kept == ["zsh-full"]
    assert "monitoring" in warnings[0] and "starship" in warnings[0]


def test_host_config_changes_are_readable():
    from machine_cli.profile import host_config_changes

    old = {
        "context": "private",
        "device": "desktop",
        "features": ["a", "b"],
        "ssh_allow_from": [],
    }
    new = {**old, "features": ["a", "c"], "ssh_allow_from": ["nas"]}
    assert host_config_changes(old, new) == ["+ c, - b", "ssh_allow_from + nas"]
    assert host_config_changes(new, {**new, "device": "server"}) == [
        "device desktop -> server"
    ]
    assert host_config_changes(new, {**new, "ansible": False}) == ["ansible off"]
    assert host_config_changes(new, new) == []


def test_update_applies_the_repo_profile_with_a_notice(tmp_path, monkeypatch):
    import machine_cli.profile as profile_mod

    cli_mod, machine, _repo = machine_env(tmp_path, monkeypatch)
    messages = []
    monkeypatch.setattr(profile_mod, "log", messages.append)
    monkeypatch.setattr(machine, "write_dotfile_groups", lambda: None)
    machine.write_profile(
        "private", "desktop", ["zsh-full", "docker"], []
    )  # hand-edited copy
    machine.host_config_path().write_text(
        cli_mod.format_profile_yaml(
            cli_mod.HostConfig("private", "desktop", ["zsh-full", "thunderbird"], [])
        )
    )

    assert machine.sync_host_config_from_repo()
    assert machine.saved_features() == ["zsh-full", "thunderbird"]
    assert any("+ thunderbird, - docker" in m for m in messages)


def test_update_check_lists_incoming_host_config_changes(tmp_path, monkeypatch):
    cli_mod, machine, repo = machine_env(tmp_path, monkeypatch)
    machine.write_profile("private", "desktop", ["zsh-full"], [])
    rel = str(machine.host_config_path().relative_to(repo))
    upstream = cli_mod.format_profile_yaml(
        cli_mod.HostConfig("private", "desktop", ["zsh-full", "thunderbird"], [])
    )

    def run(args, **_kw):
        out = upstream if args[-1] == f"origin/main:{rel}" else ""
        return subprocess.CompletedProcess(args, 0, out, "")

    monkeypatch.setattr(cli_mod.system, "run", run)
    changes = machine.incoming_host_config_changes([("M", rel)], "origin/main")
    assert changes == ["+ thunderbird"]
    assert (
        machine.incoming_host_config_changes([("M", "README.md")], "origin/main") == []
    )


def test_hosts_dir_can_point_at_the_test_fixtures(tmp_path, monkeypatch):
    _cli_mod, _machine, repo = machine_env(tmp_path, monkeypatch, hostname="ci-x")
    monkeypatch.setenv("MACHINE_HOSTS_DIR", "tests/hosts")
    machine = _cli_mod.Machine()
    assert machine.host_config_path() == repo / "tests/hosts/ci-x.yml"
