"""Shared setup for the host-profile tests (test_host_*.py)."""

from __future__ import annotations

import argparse
from pathlib import Path
from types import ModuleType

from machine_loader import load_machine_module
from package_sets import REPO

MACHINE = REPO / "machine_cli/machine"


def load_cli() -> ModuleType:
    return load_machine_module("machine_cli_hosts", MACHINE)


def point_machine_at(monkeypatch, home: Path, repo: Path) -> None:
    """Environment that makes machine use this HOME and dotfiles checkout."""
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("DOTFILES_REPO", str(repo))
    monkeypatch.setenv(
        "MACHINE_APPLIED_HOST_FILE", str(home / ".config/machine/profile.yml")
    )
    monkeypatch.setenv(
        "MISE_LOCAL_CONFIG", str(home / ".config/mise/config.local.toml")
    )
    monkeypatch.setenv("MACHINE_STATE_DIR", str(home / ".local/share/machine"))


def home_env(tmp_path: Path, monkeypatch) -> tuple[Path, Path]:
    """A dotfiles checkout and a HOME under tmp_path, with machine's paths in HOME."""
    repo = tmp_path / "dotfiles"
    (repo / "home").mkdir(parents=True)
    (repo / ".git").mkdir()
    home = tmp_path / "home"
    home.mkdir()
    point_machine_at(monkeypatch, home, repo)
    return repo, home


def machine_env(tmp_path: Path, monkeypatch, hostname: str = "testhost"):
    cli_mod = load_cli()
    repo, _home = home_env(tmp_path, monkeypatch)
    (repo / "machine" / "hosts").mkdir(parents=True)
    (repo / "ansible").mkdir(parents=True)
    monkeypatch.setattr(cli_mod.system, "hostname_short", lambda: hostname)
    machine = cli_mod.Machine()
    # never ask the real sudo from a test; the sudo tests restore the method
    monkeypatch.setattr(machine, "authenticate_sudo_for_ansible", lambda _ask: None)
    return cli_mod, machine, repo


def write_host(repo: Path, text: str, name: str = "testhost") -> Path:
    """Write the versioned host config machine/hosts/<name>.yml."""
    path = repo / "machine/hosts" / f"{name}.yml"
    path.write_text(text, encoding="utf-8")
    return path


def apply_args(**overrides: object) -> argparse.Namespace:
    """Arguments of `machine apply` for this host without sudo, as the tests use them."""
    values: dict[str, object] = {
        "limit": "",
        "playbook": "workstation",
        "no_become": True,
    }
    values.update(overrides)
    return argparse.Namespace(**values)
